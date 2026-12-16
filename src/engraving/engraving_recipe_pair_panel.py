"""Review offline recipe pairs, draft declarations and confirmed plans without writing files."""

from contextlib import contextmanager
import json

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import cam, eng_write_preflight, mixed_recipe_pair_plan, split_convex_recipe_pair_plan
from .document import WorkbenchError
from .engraving_recipe import MAX_PAIR_HANDOFF_BYTES as MAX_INPUT_BYTES, SPLIT_CONVEX_PAIR_KIND, load_pair_json
from .engraving_recipe_pair_builder import PairRecipeBuilder
from .mixed_recipe_pair_probe_panel import (
    MixedRecipePairProbePanel, SavedSplitConvexRecipePairProbePanel, SplitConvexRecipePairProbePanel,
)
from .engraving_recipe_pair_preset import (
    PROJECT_DRAFT_NAME_LIMIT, PROJECT_PLAN_SCOPE, check_project_plan_trial, project_draft_name, project_plan_name,
    valid_record_hash,
)
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_l_perimeter import MODE as ORTHOGONAL_L_PERIMETER, PAIR_MODE as ORTHOGONAL_L_PERIMETER_PAIR
from .pocket_mixed_islands import MODE as MIXED_ISLANDS
from .pocket_rectangular_island import MODE, PAIR_MODE
from .pocket_u_island import MODE as ORTHOGONAL_U_ISLAND
from .relief_finishing_panel import _FormVisibility, _text

MENU_TITLE = "两道离线配方复核…"
_PREFIX = "engravingRecipePair"
PAGE_SIZE = 24
_INPUT_FIELDS = ("assignments", "draft_hash", "operations", "document_id", "expected_revision")
_NAMES = {"on_line": "沿线", MODE: "矩形岛清料", PAIR_MODE: "双矩形岛清料",
          ORTHOGONAL_L_ISLAND: "正交 L 岛清料", ORTHOGONAL_U_ISLAND: "正交 U 岛清料",
          ORTHOGONAL_L_PERIMETER: "正交 L 外框与矩形岛清料",
          ORTHOGONAL_L_PERIMETER_PAIR: "正交 L 外框与双矩形岛清料", MIXED_ISLANDS: "矩形与正交 L 混合岛清料",
          SPLIT_CONVEX_PAIR_KIND: "斜凸原 LINE 无岛清料"}
_MOTIONS = {"approach": "垂直进入", "cut": "切削预览", "retract": "虚拟抬刀", "connect": "虚拟横移"}


def _request(text):
    parsed = load_pair_json(text, max_bytes=MAX_INPUT_BYTES)
    if type(parsed) is not dict or parsed.keys() != set(_INPUT_FIELDS):
        raise ValueError("交接只接受明确的 assignments、draft_hash、operations、document_id、expected_revision。")
    if type(parsed["document_id"]) is not str or type(parsed["expected_revision"]) is not int:
        raise ValueError("工程 ID 须为文字，修订须为整数。")
    return parsed


def _includes(settings, *kinds):
    return settings is not None and any(row["kind"] in kinds for row in settings["operations"])


def _temporary_trial(settings):
    return _includes(settings, MIXED_ISLANDS, SPLIT_CONVEX_PAIR_KIND)

def _json(value):
    # Escaped representations keep line breaks, bidi markers and rich text out of cells.
    return json.dumps(value, ensure_ascii=True, separators=(", ", ": "))


def _coords(values):
    return "，".join(str(x) for x in values)


def _button(name, text, *, prefix=_PREFIX):
    item = QPushButton(text, objectName=prefix + name)
    item.setAutoDefault(False)
    item.setDefault(False)
    return item


def _preset_report_text(report):
    lines = []
    for row in report["operations"]:
        prefix = f"第 {row['operation_index']+1} 道（{_NAMES[row['kind']]}）"
        if row["missing_fields"]:
            lines.append(prefix + "缺少：" + "、".join(row["missing_fields"]))
        for issue in row["issues"]:
            lines.append(prefix + f" [{issue['code']}]：{issue['message']}")
        if row["status"] == "ready_for_preview":
            lines.append(prefix + "当前原对象及参数已核对。")
    return "\n".join(lines)


_DRAFT_SOURCE_LABELS = {
    "PROJECT_RECIPE_SOURCE_MISSING": "原对象缺失",
    "PROJECT_RECIPE_SOURCE_CHANGED": "原几何已变化",
    "PROJECT_RECIPE_SOURCE_HIDDEN": "原对象隐藏",
    "PROJECT_RECIPE_SOURCE_LOCKED": "原对象锁定",
    "PROJECT_RECIPE_SOURCE_ROLE_CHANGED": "原对象角色冲突",
}


def _project_draft_report_text(report):
    draft = report["draft"]
    if draft is None:
        return "当前工程没有离线配方草稿。"
    lines = [
        f"名称：{json.dumps(draft['name'], ensure_ascii=False)}",
        f"草稿 ID：{draft['id']}",
        f"记录摘要：{draft['record_hash']}",
        f"预设摘要：{draft['preset']['preset_hash']}",
        "原对象可重绑，仍需另行核对交接。" if report["status"] == "ready_to_rebind" else "草稿已失效，不能重绑。",
    ]
    for row in report["source_issues"]:
        code, entity = row["code"], row["entity_id"]
        suffix = f" · 原对象 {_json(entity)}" if entity is not None else ""
        lines.append(f"{_DRAFT_SOURCE_LABELS.get(code, '当前来源不可核对')} [{code}]{suffix}")
    omitted = report["source_issue_count"] - len(report["source_issues"])
    if omitted:
        lines.append(f"另有 {omitted} 条原对象问题。")
    return "\n".join(lines)


def _eng_location_text(location):
    # Match displayed S21 action numbering; machine/MCP indices stay zero-based.
    return (f"道内动作 {location['action_index']+1}，原对象 {_json(location['entity_id'])}，"
            f"工件 XYZ ({_coords(location['start_mm'])}) → ({_coords(location['end_mm'])}) mm")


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
                lines.append(f"    {_eng_location_text(loc)}")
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


def _split_eng_report_text(report, frozen_summary):
    """Show facts, gaps and the independent S24 scope without inferring readiness."""
    original = report["source"]
    if (report["scope"] != eng_write_preflight.SPLIT_CONVEX_REVIEW_SCOPE or report["status"] != "blocked"
            or report["review_scope"] != frozen_summary["scope"] or report["review_hash"] != frozen_summary["review_hash"]
            or any(report[key] != frozen_summary[key] for key in ("document_id", "revision"))
            or any(original[key] != frozen_summary[key] for key in (
                "plan_id", "name", "record_hash", "current_batch_hash", "replay_evidence_hash"))
            or report["operation_count"] != 2 or len(report["operations"]) != 2
            or report["action_count"] != frozen_summary["step_count"] or len(report["transitions"]) != 1
            or any(report.get(key) is not False for key in (
                "can_write_eng", "supports_export", "writes_files", "physical_verified", "machine_ready",
                "active_cam_operation", "executable_model", "inter_operation_motions_generated",
                "target_event_semantics_verified"))
            or report["reference_comparison"]["status"] != "not_performed"
            or any(report["reference_comparison"].get(key) is not False for key in (
                "can_verify_target_format", "can_verify_motion_classification"))
            or cam.canonical_digest({key: value for key, value in report.items() if key != "diagnostic_hash"})
                != report["diagnostic_hash"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "写出缺项不对应本次完整双道复算。")

    lines = [
        f"方案：{_json(original['name'])} · ID {original['plan_id']}",
        f"原记录摘要：{original['record_hash']}",
        f"本次复算摘要：{report['review_hash']}",
        f"写出缺项诊断摘要：{report['diagnostic_hash']}",
        "", "已有：本道独立离线复算（不是历史刀路、活动工序或机床顺序）",
    ]
    common = set()
    s24 = []
    for lane, current in zip(report["operations"], frozen_summary["operations"], strict=True):
        if (any(lane[key] != current[key] for key in (
                    "operation_index", "operation_id", "kind", "step_count", "source", "frame", "tool", "stock"))
                or lane["source_hash"] != current["model_hash"] or lane["source_model_sha256"] != current["s14_model_hash"]
                or lane["design_preview_available"] is not True or lane["eligible_eng_source"] is not False):
            raise WorkbenchError("PREVIEW_MISMATCH", "缺项中的本道并非本次复算的原工序。")
        index = lane["operation_index"] + 1
        frame, tool, stock = (lane[key] for key in ("frame", "tool", "stock"))
        facts, kind = lane["observed_motion"], _NAMES[lane["kind"]]
        arcs = facts["arc_direction_counts"]
        blocker = lane["source_blocker"]
        geometry = lane["s24_plan_geometry"]
        lines.extend((
            f"第 {index} 道 · {kind} · 原工序 {lane['operation_id']} · {lane['step_count']} 个动作。",
            f"  本道声明：工件系 {_json(frame['frame_id'])}，图纸 XY 原点 ({_coords(frame['origin_drawing_xy_mm'])}) mm；"
            f"刀具 {_json(tool['tool_id'])} Ø{tool['diameter_mm']} mm；"
            f"毛坯 {_json(stock['stock_id'])}，厚 {stock['thickness_mm']} mm。",
            f"  直线切段 {geometry['line_cut_positions']}；真 XY 弧：顺时针 {arcs['clockwise']}，"
            f"逆时针 {arcs['counterclockwise']}；虚拟横移 {facts['virtual_connection_count']}。"
            f"本道虚拟安全 Z {lane['safety_z_mm']} mm；进给与主轴没有目标工艺证据。",
            f"  来源不可用于写出 [{blocker['code']}]：{blocker['reason']}",
        ))
        for label, key in (("首个实际切段", "first_cut_or_drill"), ("末个实际切段", "last_cut_or_drill")):
            loc = facts[key]
            lines.append(f"  {label}：{_eng_location_text(loc)}")
            if witness := loc.get("scan_witness"):
                def edges(edge_key):
                    return "、".join(f"原边 {edge['edge_index']+1} {_json(edge['entity_id'])}"
                                    f"（{'反向' if edge['reverse'] else '沿原方向'}）" for edge in witness[edge_key])
                lines.append(f"    层 {witness['layer_index']+1} · 扫描行 {witness['scan_row']+1} · "
                             f"起点限制原边：{edges('start_edges')}；末点限制原边：{edges('end_edges')}。")
        for item in lane["action_requirements"]:
            locations = item["locations"]
            lines.append(f"  [{item['code']}] {item['reason']} 涉及 {item['affected_count']} 个动作，列出 {len(locations)} 处。")
            for loc in locations:
                detail = _eng_location_text(loc)
                if "arc" in loc:
                    arc = loc["arc"]
                    detail += f"；带符号真弧 {arc['sweep_deg']:+}° · 圆心 ({_coords(arc['center_mm'])}) mm"
                elif "virtual_safety_plane_z_mm" in loc:
                    detail += f"；仅虚拟安全 Z {loc['virtual_safety_plane_z_mm']} mm"
                lines.append(f"    {detail}")
        common.update(lane["common_unverified_codes"])
        lines.append("")
        s24.append(f"  第 {index} 道：直线切段位置 {geometry['line_cut_positions']}，真半周弧 "
                   f"{geometry['true_xy_half_turn_cuts']}，其它真弧 {geometry['other_true_xy_arc_cuts']}，"
                   f"非切段 {geometry['non_cut_actions_not_comparable']} 不可比。")

    lines.append("仍缺：目标文件、工艺及控制器证据")
    for item in report["requirements"]:
        if item["code"] in common:
            lines.append(f"  [{item['code']}] {item['reason']}")
    lines.extend(("", "道间转接尚未证明（不是新增连接）"))
    transition, = report["transitions"]
    if (transition["status"] != "unresolved" or transition["inter_operation_motion_present"] is not False
            or transition["same_mechanical_setup_verified"] is not False
            or (transition["from_operation_index"], transition["to_operation_index"]) != (0, 1)
            or (transition["from_operation_id"], transition["to_operation_id"])
                != tuple(lane["operation_id"] for lane in report["operations"])):
        raise WorkbenchError("PREVIEW_MISMATCH", "缺项中的道间范围不对应原两道。")
    for label, key in (("第 1 道原末动作", "outgoing_last_original_action"),
                       ("第 2 道原首动作", "incoming_first_original_action")):
        loc = transition[key]
        lines.append(f"  {label} · 仅本道工件系 {_json(loc['frame_id'])}：{_eng_location_text(loc)}")
    same = transition["same_declared_context"]
    lines.append("  声明比较：" + "；".join(f"{label}{'相同' if same[key] else '不同'}"
                                          for key, label in (("stock", "毛坯"), ("tool", "刀具"), ("frame", "工件坐标"))) + "。")
    for item in transition["requirements"]:
        lines.append(f"  [{item['code']}] {item['reason']}")
    lines.extend(("", "S24 可另做的只读对照（本次未执行，未读参考）", *s24,
                  "  可去「加工 → 斜凸双道方案 · 对照 ENG 参考…」另行明确指定参考和各道映射。"
                  "几何匹配不是格式、运动类别或控制器验收。"))
    return "\n".join(lines)


def _checked_pair_page(result, summary, path, operation_index, offset, limit):
    # Compare the wire page with the already checked typed actions, not a
    # second calculation or any reinterpreted geometry.
    lane = summary["operations"][operation_index]
    end = offset + limit
    expected = {"operation_index": operation_index, "model_hash": lane["model_hash"], "offset": offset,
                "next_offset": end if end < len(path.steps) else None,
                "steps": [{"index": i, **step.as_dict()} for i, step in enumerate(path.steps[offset:end], offset)]}
    if result != summary | {"page": expected}:
        raise WorkbenchError("PREVIEW_MISMATCH", "分层分页不属于本次两道冻结动作或原线见证。")
    return result


class _PairReview(QWidget):
    def __init__(self, is_current, page, *, prefix=_PREFIX, digest_key="batch_hash", digest_label="整组摘要",
                 pair_paths=lambda snapshot: snapshot[0]):
        super().__init__()
        self._is_current, self._page, self._pair_paths = is_current, page, pair_paths
        self._digest_key, self._digest_label = digest_key, digest_label
        view = QVBoxLayout(self)
        self.summary = QPlainTextEdit(objectName=prefix + "Summary", readOnly=True)
        self.summary.setAccessibleName("有序工序与整组摘要")
        self.summary.setMaximumHeight(110)
        view.addWidget(self.summary)
        self.operation = QComboBox(objectName=prefix + "Operation")
        self.operation.setAccessibleName("要查看的独立工序")
        nav = QHBoxLayout()
        nav.addWidget(self.operation, 1)
        self.layer = QComboBox(objectName=prefix + "ReviewLayer")
        self.layer.setAccessibleName("跳到斜凸清料的实际切深层")
        self.layer.setPlaceholderText("跳到实际清料层")
        self.layer.hide()
        nav.addWidget(self.layer)
        view.addLayout(nav)
        self.info = _text(prefix + "OperationInfo")
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        view.addWidget(self.info)
        self.table = QTableWidget(0, 7, objectName=prefix + "Table")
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
        self.detail = QPlainTextEdit(objectName=prefix + "Detail", readOnly=True)
        self.detail.setAccessibleName("选中动作的原始字段")
        self.detail.setMaximumHeight(108)
        view.addWidget(self.detail)
        nav = QHBoxLayout()
        self.page_label = _text(prefix + "Page")
        self.previous = _button("Previous", "上一页", prefix=prefix)
        self.next = _button("Next", "下一页", prefix=prefix)
        nav.addWidget(self.page_label, 1)
        nav.addWidget(self.previous)
        nav.addWidget(self.next)
        view.addLayout(nav)
        self.operation.currentIndexChanged.connect(lambda index: self._draw(index, 0))
        self.layer.activated.connect(self._jump_layer)
        self.table.itemSelectionChanged.connect(self._select)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self._draw_epoch = 0
        self.clear()

    def clear(self):
        self._draw_epoch += 1
        self.snapshot = self.offset = self.next_offset = None
        self._mixed_layers = {}
        self._split_edges, self._split_rows, self._split_lane = (), (), None
        with QSignalBlocker(self.layer):
            self.layer.clear()
            self.layer.hide()
        with QSignalBlocker(self.operation):
            self.operation.clear()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        for field in (self.summary, self.info, self.detail, self.page_label):
            field.clear()
        self.info.setAccessibleDescription("")
        for control in (self.operation, self.previous, self.next):
            control.setEnabled(False)

    def install(self, snapshot, *, heading=None):
        self.clear()
        self.snapshot = snapshot
        report = snapshot[1]
        lines = [] if heading is None else [heading]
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
        lines.append(f"{self._digest_label}：{report[self._digest_key]}")
        self.summary.setPlainText("\n".join(lines))
        self.operation.setEnabled(True)
        self._draw(0, 0)

    def _draw(self, index, offset):
        if self.snapshot is None or index not in (0, 1) or not self._is_current():
            return
        snapshot = self.snapshot
        self._draw_epoch += 1
        mark = self._draw_epoch
        result = self._page(snapshot, index, offset, PAGE_SIZE, snapshot[1][self._digest_key])
        if result is None or mark != self._draw_epoch or self.snapshot is not snapshot or not self._is_current():
            return
        summary, page = result["operations"][index], result["page"]
        frame, tool, stock = (summary[key] for key in ("frame", "tool", "stock"))
        ids = ", ".join(_json(key) for key in summary["entity_ids"][:8])
        if len(summary["entity_ids"]) > 8:
            ids += f"（共 {len(summary['entity_ids'])} 个；各动作可查原 ID）"
        feed, spindle = (summary["machine_parameters"][key] for key in ("feed_mm_min", "spindle_rpm"))
        feed = f"{feed} mm/min" if feed is not None else "未知"
        spindle = f"{spindle} r/min" if spindle is not None else "未知"
        limits = {
            ORTHOGONAL_L_ISLAND: "\n有离线切线进入原凹角；方形外扩可能留余料，不代表完整覆盖。",
            ORTHOGONAL_U_ISLAND: "\n各层有实际切线进入 U 岛原凹道；方形外扩可能留余料，不代表完整覆盖。",
            ORTHOGONAL_L_PERIMETER: "\n两条原臂延伸区都有离线切线；方角缓冲可能留余料，不代表完整覆盖。",
            ORTHOGONAL_L_PERIMETER_PAIR: "\n两条原臂和两个原矩形岛各自两侧都有离线切线；可能留余料，不代表完整覆盖。",
        }.get(summary["kind"], "")
        self._mixed_layers = {}
        split = summary["kind"] == SPLIT_CONVEX_PAIR_KIND
        self._split_edges = summary["source_edges"] if split else ()
        self._split_rows = summary["scan_rows"] if split else ()
        if split:
            limits = ("\n斜凸原 LINE 无岛清料：不保证完整去料；表中首原线 ID 只是动作锚点。"
                      "切段详情可核实际层、扫描行与起末原边；虚拟连接不算切削。"
                      + ("仅临时复核。" if self._digest_key == "batch_hash" else "仅本次只读复算，不是历史刀路。"))
        if self._split_lane != (index if split else None):
            self._split_lane = index if split else None
            with QSignalBlocker(self.layer):
                self.layer.clear()
                self.layer.setVisible(split)
                if split:
                    for action, step in enumerate(self._pair_paths(snapshot)[index].steps):
                        if step.motion == "cut" and step.path_ref[1] == 0:
                            self.layer.addItem(f"第 {step.path_ref[0]+1} 层 · Z {step.end[2]} mm", action)
                    self.layer.setCurrentIndex(-1)
        if summary["kind"] == MIXED_ISLANDS:
            witness = summary["mixed_island_pair_witnesses"]
            # Only values from the guarded page, already bound to this batch
            # and this lane's actual model; no UI path inference.
            self._mixed_layers = {row["layer_index"]: row for row in witness["layers"]}
            action_note = ("此页只复核；可另到混合双岛已核方案页确认。"
                           if self._digest_key == "batch_hash" else "这些是本次按原声明新算的见证。")
            limits = (f"\n矩形岛 {_json(witness['rectangular_island_id'])}；L 岛 {_json(witness['orthogonal_l_island_id'])}。"
                      f"{len(witness['layers'])} 层各有分隔两岛的同排三段与进入原 L 岛凹角的切线。"
                      + action_note + "没有预设或 ENG 缺项。")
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

    def _jump_layer(self, index):
        if self.snapshot is None or self._split_lane is None or index < 0 or not self._is_current():
            return
        action, lane = self.layer.itemData(index), self._split_lane
        offset = action // PAGE_SIZE * PAGE_SIZE
        self._draw(lane, offset)
        if self._split_lane == lane and self.snapshot is not None and self.offset == offset and self._is_current():
            self.table.selectRow(action - offset)

    def _select(self):
        if self.snapshot is None or not self._is_current():
            return
        item = self.table.item(self.table.currentRow(), 0)
        if item is None or not self.table.selectedItems():
            self.detail.clear()
            return
        step = item.data(Qt.ItemDataRole.UserRole)
        ref = step.get("path_ref")
        witness = self._mixed_layers.get(ref[0]) if ref else None
        text = "工件 XYZ 按本工序坐标系；Z 为离线设计值。\n"
        if witness is not None:
            actions = "、".join(str(index + 1) for index in witness["cut_action_indices"])
            text += (f"本层混合岛几何见证：Z={witness['depth_mm']} mm，同排 Y={witness['work_y_mm']} mm，"
                     f"三条切段为道内动作 {actions}（按 X 排列），"
                     f"原 L 凹角切段为动作 {witness['concavity_action_index'] + 1}（与表格同序号）。\n")
        if self._split_rows and step["motion"] == "cut" and ref is not None:
            row = self._split_rows[ref[1]]

            def edge_labels(indices):
                return "、".join(f"原边 {i+1} {_json(self._split_edges[i]['entity_id'])}"
                                f"（{'反向' if self._split_edges[i]['reverse'] else '沿原方向'}）" for i in indices)

            text += (f"清料第 {ref[0]+1} 层 · 扫描行 {ref[1]+1} · 切深 Z={step['end_mm'][2]} mm。\n"
                     f"起点限制原边：{edge_labels(row['start_edge_indices'])}；"
                     f"末点限制原边：{edge_labels(row['end_edge_indices'])}。\n")
        self.detail.setPlainText(text + json.dumps(step, ensure_ascii=True, indent=2))



_PLAN_PREFIX = _PREFIX + "Plan"
_MIXED_PLAN_PREFIX = _PREFIX + "MixedPlan"
_SPLIT_PLAN_PREFIX = _PREFIX + "SplitConvexPlan"
_PLAN_ACTIONS = {"store": "存入", "replace": "替换", "remove": "移除"}
_PLAN_READ_SCOPE = "offline_project_recipe_pair_plan_review"


def _project_plan_report_text(result, *, mixed=False, split=False):
    record = result["plan"]
    if result["status"] == "different_variant":
        return ("已核槽由原单矩形岛方案占用；请到「工程已核方案」查看。不能从混合页替换或移除。"
                if mixed else "已核槽由混合双岛方案占用；请到「混合双岛已核方案」查看，不是本页的单矩形岛方案。")
    if record is None:
        return ("当前工程没有已核斜凸双道离线方案。" if split else
                "当前工程没有已核混合双岛离线方案。" if mixed else "当前工程没有已核两道离线方案。")
    text = [f"名称：{json.dumps(record['name'], ensure_ascii=False)}", f"方案 ID：{record['id']}",
            f"记录摘要：{record['record_hash']}",
            ("原来源匹配。尚未计算本次动作，另点重算。" if result["status"] == "ready_to_recalculate" else
             "已核方案来源失效，不能读取动作。可复核新试算后明确替换，或移除本记录。")]
    if mixed:
        mixed_labels = {"rectangle": "原矩形岛", "orthogonal_l": "原正交 L 岛"}
        for index, island in enumerate(record["islands"], 1):
            text.append(f"原岛 {index}：{mixed_labels[island['shape']]} {_json(island['entity_id'])}")
        text.append("按原道序：" + " → ".join(_NAMES[row["kind"]] for row in record["operations"]) + "。")
    if split:
        text.append(f"两道复算证据摘要：{record['replay_evidence_hash']}")
        for index, op in enumerate(record["operations"], 1):
            spec = op["recipe"]
            frame, tool, stock = (spec[key] for key in ("frame", "tool", "stock"))
            text.extend((
                f"第 {index} 道 · {_NAMES[op['kind']]}",
                f"原工件系 {_json(frame['frame_id'])}；图纸原点 ({_coords(frame['origin_drawing_xy_mm'])}) mm；"
                f"刀具 {_json(tool['tool_id'])} Ø{tool['diameter_mm']} mm；毛坯 {_json(stock['stock_id'])}。",
                f"目标切深 {spec['depth_mm']} mm；最大层深 {spec['max_stepdown_mm']} mm；虚拟安全 Z {spec['safety_z_mm']} mm。"
                + (f"清料行距 {spec['stepover_mm']} mm。" if op["kind"] == SPLIT_CONVEX_PAIR_KIND else ""),
            ))
            if op["kind"] == SPLIT_CONVEX_PAIR_KIND:
                for i, edge in enumerate(op["edges"], 1):
                    text.append(f"原边 {i} {_json(edge['entity_id'])}（{'反向' if edge['reverse'] else '沿原方向'}）")
            else:
                text.append("原沿线对象：" + "、".join(_json(key) for key in spec["entity_ids"]))
    for row in result["source_issues"]:
        code, entity = row["code"], row["entity_id"]
        suffix = f" · 原对象 {_json(entity)}" if entity is not None else ""
        text.append(f"{_DRAFT_SOURCE_LABELS.get(code, '来源不可复算')} [{code}]{suffix}")
    omitted = result["source_issue_count"] - len(result["source_issues"])
    if omitted:
        text.append(f"另有 {omitted} 条原对象问题。")
    return "\n".join(text)


class _SavedPairPlan(QWidget):
    """Distinct plan slot and one read-only recalculation after an explicit click."""

    def __init__(self, commands, guard, active, trial, refresh, committed_here, *, variant=None):
        super().__init__()
        self._variant = variant
        self._mixed = mixed = variant == mixed_recipe_pair_plan.VARIANT
        self._split = split = variant == split_convex_recipe_pair_plan.VARIANT
        if split:
            prefix, self._stem = _SPLIT_PLAN_PREFIX, "split_convex_recipe_pair_plan"
            self._scope, self._read_scope = split_convex_recipe_pair_plan.SCOPE, split_convex_recipe_pair_plan.REVIEW_SCOPE
        elif mixed:
            prefix, self._stem = _MIXED_PLAN_PREFIX, "mixed_recipe_pair_plan"
            self._scope, self._read_scope = mixed_recipe_pair_plan.SCOPE, mixed_recipe_pair_plan.REVIEW_SCOPE
        else:
            prefix, self._stem = _PLAN_PREFIX, "recipe_pair_plan"
            self._scope, self._read_scope = PROJECT_PLAN_SCOPE, _PLAN_READ_SCOPE
        self._c, self._guard, self._trial = commands, guard, trial
        self._active = lambda: active(self)
        self._refresh, self._committed_here = refresh, committed_here
        self.epoch, self.seen, self.pending, self.busy = 0, None, None, False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)
        self.overview = QWidget()
        view = QVBoxLayout(self.overview)
        recipe_type = ("沿线＋斜凸原 LINE 无岛清料" if split else
                       "沿线＋矩形与正交 L 混合双岛" if mixed else "沿线＋矩形外框单矩形岛")
        record_note = ("本页使用独立工程槽，不存动作，不进入设备或输出。" if split else "两种方案共用一槽。")
        view.addWidget(_text(prefix + "Instructions",
            f"已核方案与配方草稿分开。存入或替换须有本窗口刚完成的{recipe_type}试算。"
            f"不能含进给或转速记录。{record_note}确认仅改内存；另用普通保存或另存为。"))
        read_label = "读取斜凸已核方案" if split else "读取混合已核方案" if mixed else "读取工程已核方案"
        self.inspect = _button("Inspect", read_label, prefix=prefix)
        view.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.report = QPlainTextEdit(objectName=prefix + "Report", readOnly=True)
        self.report.setAccessibleName("工程已核方案名称、原身份摘要与来源状态")
        view.addWidget(self.report, 1)
        self.name = QLineEdit(objectName=prefix + "Name")
        self.name.setMaxLength(PROJECT_DRAFT_NAME_LIMIT)
        self.name.setPlaceholderText("手填要存入或替换的方案名称（不是路径）")
        self.name.setAccessibleName("要存入或替换的已核方案名称")
        view.addWidget(self.name)
        self.status = _text(prefix + "Status")
        view.addWidget(self.status)
        options = QHBoxLayout()
        self.stage = {"store": _button("StageSave", "准备存入方案", prefix=prefix),
                      "replace": _button("StageReplace", "准备替换方案", prefix=prefix),
                      "remove": _button("StageRemove", "准备移除方案", prefix=prefix)}
        self.recalculate = _button("Recalculate", "重算并只读查看两道", prefix=prefix)
        for mode, button in self.stage.items():
            options.addWidget(button)
            button.clicked.connect(lambda _checked=False, action=mode: self.prepare(action))
        options.addWidget(self.recalculate)
        options.addStretch(1)
        view.addLayout(options)
        ask = QHBoxLayout()
        self.confirm = _button("Confirm", "确认更改", prefix=prefix)
        self.cancel = _button("Cancel", "取消更改", prefix=prefix)
        ask.addWidget(self.confirm)
        ask.addWidget(self.cancel)
        ask.addStretch(1)
        view.addLayout(ask)
        self.stack.addWidget(self.overview)

        page = self._split_page if split else self._method("_page_project_{}")
        review_options = {"pair_paths": lambda frozen: frozen[0][0]} if split else {}
        self.result = _PairReview(self._can_browse, page, prefix=prefix, digest_key="review_hash",
                                  digest_label="本次复算摘要", **review_options)
        self.result_tabs = self.probe = self.probe_view = None
        self.result_view = self.actions_view = self.result
        self.back = _button("Back", "返回工程方案记录（清除本次动作）", prefix=prefix)
        if mixed or split:
            self.result_view = QWidget()
            results = QVBoxLayout(self.result_view)
            results.setContentsMargins(0, 0, 0, 0)
            self.result_tabs = QTabWidget(objectName=prefix + "ResultTabs")
            results.addWidget(self.result_tabs, 1)
            if split:
                self.actions_view = QScrollArea(objectName=prefix + "ActionsScroll", widgetResizable=True)
                self.actions_view.setWidget(self.result)
            self.result_tabs.addTab(self.actions_view, "分层动作")
            if split:
                self.probe = SavedSplitConvexRecipePairProbePanel(
                    self._c, self._probe_current, self._split_probe_binding, self._split_probe_failed,
                )
                self.probe_view = QScrollArea(objectName=prefix + "ProbeScroll", widgetResizable=True)
                self.probe_view.setWidget(self.probe)
            else:
                self.probe_view = self.probe = MixedRecipePairProbePanel(self._c, self._probe_current)
            self.result_tabs.addTab(self.probe_view, "两道样点")
            self.result_tabs.currentChanged.connect(self._probe_tab_changed)
        self.eng_view = self.eng_inspect = None
        if split:
            nav = QHBoxLayout()
            self.eng_inspect = _button("EngInspect", "查看 ENG 写出缺项…", prefix=prefix)
            nav.addWidget(self.back)
            nav.addWidget(self.eng_inspect)
            nav.addStretch(1)
            self.result_view.layout().addLayout(nav)
        else:
            self.result_view.layout().addWidget(self.back, alignment=Qt.AlignmentFlag.AlignLeft)
        self.stack.addWidget(self.result_view)
        if split:
            self.eng_view = QWidget()
            diagnostic = QVBoxLayout(self.eng_view)
            self.eng_status = _text(prefix + "EngStatus", "写出阻断：此页只定位缺项，不能生成 ENG、启动设备或授予权限。")
            self.eng_report = QPlainTextEdit(objectName=prefix + "EngReport", readOnly=True)
            self.eng_report.setAccessibleName("斜凸双道实际证据、待补缺项和 S24 只读边界")
            self.eng_back = _button("EngBack", "返回分层动作（关闭缺项说明）", prefix=prefix)
            diagnostic.addWidget(self.eng_status)
            diagnostic.addWidget(self.eng_report, 1)
            diagnostic.addWidget(self.eng_back, alignment=Qt.AlignmentFlag.AlignLeft)
            self.stack.addWidget(self.eng_view)
            self.eng_inspect.clicked.connect(self._diagnose_eng)
            self.eng_back.clicked.connect(self._leave_eng)
        self.name.textChanged.connect(self._field_changed)
        self.inspect.clicked.connect(self.read_slot)
        self.recalculate.clicked.connect(self.recalculate_pair)
        self.confirm.clicked.connect(self.confirm_change)
        self.cancel.clicked.connect(self._field_changed)
        self.back.clicked.connect(self._field_changed)
        self.sync()

    def _method(self, pattern):
        return getattr(self._c, pattern.format(self._stem))

    def _split_page(self, frozen, index, offset, limit, digest):
        ticket = self.epoch
        try:
            result = self._method("_page_project_{}")(frozen, index, offset, limit, digest)
            if not self._live(ticket) or self.result.snapshot is not frozen or not self._can_browse():
                return None
            return _checked_pair_page(result, frozen[1], frozen[0][0][index], index, offset, limit)
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
            if self._live(ticket) and self.result.snapshot is frozen:
                self._read_failure(error)
            return None

    def _read_failure(self, error):
        self._clear_page()
        message = (f"[{error.code}]：{error}" if isinstance(error, WorkbenchError)
                   else "[PREVIEW_MISMATCH]：两道复算的动作、原边或分页证据不完整")
        self.status.setText(f"未得到完整的两道复算 {message}。未显示任何动作。")
        self.sync()

    def _trial_issue(self, trial):
        if trial is None:
            return "尚无本窗口实际计算的当前两道试算。"
        handoff, snapshot = trial
        summary = snapshot[1]
        if (summary.get("scope") != "offline_engraving_recipe_pair"
                or summary.get("draft_hash") != handoff["draft_hash"]
                or not self._matches_guard(summary)
                or not valid_record_hash(summary.get("batch_hash"))):
            return "当前试算摘要不对应原交接与工程修订。"
        try:
            if self._split:
                split_convex_recipe_pair_plan.check_pair(handoff["operations"])
            elif self._mixed:
                mixed_recipe_pair_plan.check_pair(handoff["operations"])
            else:
                check_project_plan_trial(handoff["operations"])
        except WorkbenchError as error:
            return str(error)
        return ""

    def sync(self):
        if not isValid(self):
            return
        active = self._active() and not self.busy and self.stack.currentWidget() is self.overview
        seen = self.seen is not None
        filled = seen and self.seen["plan"] is not None
        empty = seen and self.seen["status"] == "empty"
        pending = self.pending is not None
        try:
            project_plan_name(self.name.text())
            named = True
        except WorkbenchError:
            named = False
        issue = self._trial_issue(self._trial()) if active else ""
        for mode, can_change in (("store", empty and named), ("replace", filled and named), ("remove", filled)):
            widget = self.stage[mode]
            widget.setToolTip(issue if mode != "remove" else "只移除当前方案记录，不动工序或图纸。")
            widget.setEnabled(active and can_change and not pending and (mode == "remove" or not issue))
        self.inspect.setEnabled(active and not pending)
        self.name.setEnabled(active)
        self.recalculate.setEnabled(active and filled and self.seen["status"] == "ready_to_recalculate" and not pending)
        for widget in (self.confirm, self.cancel):
            widget.setVisible(pending)
            widget.setEnabled(active and pending)
        if self.probe is not None:
            self.probe.sync()
        if self.eng_inspect is not None:
            self.eng_inspect.setEnabled(not self.busy and self.result.snapshot is not None and self._can_browse())
            self.eng_back.setEnabled(not self.busy and self._active() and self.stack.currentWidget() is self.eng_view)

    def clear(self):
        if not isValid(self):
            return
        self.epoch += 1
        self.seen = self.pending = None
        self._clear_page()
        self.status.clear()
        self.report.clear()
        self.sync()

    def _field_changed(self, *_):
        self.epoch += 1
        self.pending = None
        self._clear_page()
        if self.seen is not None:
            self._slot_message()
        else:
            self.status.clear()
        self.sync()

    def _clear_page(self):
        self.result.clear()
        if self.eng_view is not None:
            self.eng_report.clear()
        if self.probe is not None:
            self.probe.clear_binding()
            with QSignalBlocker(self.result_tabs):
                self.result_tabs.setCurrentIndex(0)
        self.stack.setCurrentWidget(self.overview)

    def _slot_message(self):
        issue = self._trial_issue(self._trial())
        self.status.setText("已读取工程记录，未试算或写盘。" + (f" 存入／替换：{issue}" if issue else ""))

    def _can_browse(self):
        return (self._active() and self.stack.currentWidget() is self.result_view
                and (self.result_tabs is None or self.result_tabs.currentWidget() is self.actions_view))

    def _probe_current(self, frozen):
        return (self._active() and self.result.snapshot is frozen and self.stack.currentWidget() is self.result_view
                and self.result_tabs.currentWidget() is self.probe_view)

    def _split_probe_binding(self, frozen):
        if not self._probe_current(frozen) or self.seen is None or self.seen["plan"] is None:
            raise WorkbenchError("PREVIEW_MISMATCH", "当前样点不再绑定斜凸双道已核方案。")
        row = self.seen["plan"]
        return {"plan_id": row["id"], "name": row["name"], "record_hash": row["record_hash"],
                "review_hash": frozen[1]["review_hash"], **self._guard}

    def _split_probe_failed(self, message):
        self._clear_page()
        self.status.setText(f"原两道复算已清除：{message} 请重新读取和复算。")
        self.sync()

    def _probe_tab_changed(self, *_):
        if self.result_tabs.currentWidget() is not self.probe_view:
            self.probe.leave()
        self.sync()

    def _live(self, ticket):
        return isValid(self) and self._active() and self.epoch == ticket

    def _matches_guard(self, report):
        return (report.get("document_id") == self._guard["document_id"]
                and report.get("revision") == self._guard["expected_revision"])

    @contextmanager
    def _working(self):
        self.busy = True
        self._refresh()
        try:
            yield
        finally:
            self.busy = False
            self._refresh()

    def read_slot(self):
        if self.busy or not self.inspect.isEnabled() or not self._active():
            return
        self.clear()
        ticket = self.epoch
        with self._working():
            try:
                result = self._method("inspect_project_{}")(**self._guard)
                if not self._live(ticket):
                    return
                if (result.get("scope") != self._scope or not self._matches_guard(result)
                        or self._split and result.get("status") not in ("empty", "ready_to_recalculate", "stale")):
                    raise WorkbenchError("STALE_DOCUMENT", "已核方案状态不属于当前工程修订或类型。")
                record = result["plan"]
                if record is not None and record.get("variant") != self._variant:
                    raise WorkbenchError("PREVIEW_MISMATCH", "已核槽记录不属于此方案类型。")
                text = _project_plan_report_text(result, mixed=self._mixed, split=self._split)
                self.seen = result
                self.report.setPlainText(text)
                if self._live(ticket) and self.seen is result:
                    self._slot_message()
            except WorkbenchError as error:
                if self._live(ticket):
                    self.status.setText(f"未读取已核方案 [{error.code}]：{error}")

    def prepare(self, mode):
        if self.busy or not self._active() or not self.stage[mode].isEnabled():
            return
        trial = None if mode == "remove" else self._trial()
        if mode != "remove" and self._trial_issue(trial):
            return
        ticket, seen = self.epoch, self.seen
        current = seen["plan"]
        try:
            if trial is not None:
                request, snapshot = trial
                if self._mixed or self._split:
                    # Validate the already visible batch and witness digest;
                    # only the later explicit confirmation recalculates.
                    self._c._page_engraving_recipe_pair(snapshot, 0, 0, 1, snapshot[1]["batch_hash"])
                else:
                    self._c._require_project_pair_paths(snapshot, request)
        except WorkbenchError as error:
            if self._live(ticket):
                self.status.setText(f"未准备存入已核方案 [{error.code}]：{error}")
            return
        if not self._live(ticket) or self.seen is not seen or (trial is not None and self._trial() is not trial):
            return
        name = current["name"] if mode == "remove" else self.name.text()
        self.pending = (mode, seen, trial, name, ticket)
        action = _PLAN_ACTIONS[mode]
        self.confirm.setText(f"确认在内存{action}方案")
        detail = f"原批次摘要：{trial[1][1]['batch_hash']}。" if trial else ""
        if self._split and current is not None:
            detail += f"目标为已读取的「{current['name']}」；原 ID 与原记录摘要见上。"
        self.status.setText(f"待确认：{action}方案「{name}」。{detail}不会写盘或加入加工工序。")
        self.sync()

    def confirm_change(self):
        pending = self.pending
        if self.busy or pending is None or not self.confirm.isEnabled():
            return
        mode, seen, trial, name, ticket = pending

        def current():
            return (self._live(ticket) and self.pending is pending and self.seen is seen
                    and (mode == "remove" or self.name.text() == name and self._trial() is trial))

        if not current():
            return
        with self._working():
            try:
                record = seen["plan"]
                if mode == "remove":
                    remove = self._method("_remove_project_{}")
                    confirmed = {"confirmed": True} if self._split else {}
                    result = remove(record["id"], name, record["record_hash"], **self._guard, view_current=current, **confirmed)
                else:
                    replace_guard = {} if record is None else {
                        "expected_plan_id": record["id"], "expected_record_hash": record["record_hash"],
                    }
                    request, snapshot = trial
                    confirm = self._method("_confirm_project_{}")
                    result = confirm(name, request, snapshot[1]["batch_hash"], **self._guard, confirmed=True,
                                     view_current=current, **replace_guard)
                if result["changed"]:
                    if self._committed_here(result):
                        self.status.setText(f"已在工程内存{_PLAN_ACTIONS[mode]}方案，未写盘。"
                                            "请用普通保存；继续查看请关闭并重开本窗口。")
                elif current():
                    self._field_changed()
                    self.status.setText("名称与原声明均未变化，没有新增历史或写盘。")
            except WorkbenchError as error:
                if current():
                    self.clear()
                    self.status.setText(f"未更改已核方案 [{error.code}]：{error}。请重新读取。")

    def _leave_eng(self):
        if self.busy or not self._active() or self.stack.currentWidget() is not self.eng_view:
            return
        self.epoch += 1
        self.eng_report.clear()
        self.stack.setCurrentWidget(self.result_view)
        self.sync()

    def _diagnose_eng(self):
        if self.busy or not self._can_browse() or not self.eng_inspect.isEnabled():
            return
        frozen, seen, ticket = self.result.snapshot, self.seen, self.epoch
        if frozen is None or seen is None:
            return
        summary, record = frozen[1], seen["plan"]

        def current(view):
            return (self._live(ticket) and self.seen is seen and self.result.snapshot is frozen
                    and self.stack.currentWidget() is view)

        self.eng_report.clear()
        with self._working():
            try:
                result = self._c.inspect_project_split_convex_recipe_pair_eng_requirements(
                    record["id"], record["name"], record["record_hash"], **self._guard, review_hash=summary["review_hash"],
                )
                if not current(self.result_view):
                    return
                text = _split_eng_report_text(result, summary)
                if not current(self.result_view):
                    return
                self.stack.setCurrentWidget(self.eng_view)
                if current(self.eng_view):
                    self.eng_report.setPlainText(text)
            except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError) as issue:
                if current(self.result_view) or current(self.eng_view):
                    self._clear_page()
                    problem = (f"[{issue.code}]：{issue}" if isinstance(issue, WorkbenchError)
                               else "[PREVIEW_MISMATCH]：没有完整的本次原两道证据")
                    self.status.setText(f"未显示任何写出缺项：{problem}。请重新复算。")

    def recalculate_pair(self):
        if self.busy or not self._active() or not self.recalculate.isEnabled():
            return
        seen, ticket = self.seen, self.epoch
        record = seen["plan"]
        self.result.clear()
        with self._working():
            try:
                snapshot = self._method("_project_{}_snapshot")
                frozen = snapshot(record["id"], record["name"], record["record_hash"], **self._guard)
                if not self._live(ticket) or self.seen is not seen:
                    return
                summary = frozen[1]
                if (not self._matches_guard(summary) or summary.get("scope") != self._read_scope
                        or (summary.get("plan_id"), summary.get("name"), summary.get("record_hash"))
                            != (record["id"], record["name"], record["record_hash"])
                        or not valid_record_hash(summary.get("review_hash"))
                        or self._split and summary.get("replay_evidence_hash") != record["replay_evidence_hash"]):
                    raise WorkbenchError("PREVIEW_MISMATCH", "复算快照不属于当前方案与工程。")
                self.stack.setCurrentWidget(self.result_view)
                if not self._live(ticket) or self.seen is not seen or self.stack.currentWidget() is not self.result_view:
                    return
                self.result.install(frozen, heading="按已存原声明新算的两道动作（只读，不是历史刀路或设备输出）。")
                if self._live(ticket) and self.result.snapshot is frozen and self.probe is not None:
                    self.probe.install(frozen)
                if not self._live(ticket) and isValid(self.result) and self.result.snapshot is frozen:
                    self._clear_page()
            except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
                if not self._split and not isinstance(error, WorkbenchError):
                    raise
                if self._live(ticket) and self.seen is seen:
                    self._read_failure(error)


class _PairReviewVisibility(_FormVisibility):
    """Restore an empty command's controls, not an invalidated result."""

    def __init__(self, dialog, window, clear, resume):
        super().__init__(dialog, window, clear)
        self._resume = resume

    def eventFilter(self, watched, event):
        super().eventFilter(watched, event)
        if event.type() == QEvent.Type.Show or (
                event.type() == QEvent.Type.WindowStateChange and not watched.isMinimized()):
            QTimer.singleShot(0, self, self._resume)
        return False


def open_engraving_recipe_pair(window):
    commands = window.commands
    doc, guard = commands.document, commands.guard()
    drawing, selection_epoch = doc.drawing, doc.selection_epoch
    widgets = window._command_form("两道离线配方复核（不自动写盘）")
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(790, 610)
    scope = _text(_PREFIX + "Scope",
                  "同图并列一道沿线与一道支持的清料，每道独立坐标系。"
                  "不拼接、不保存加工工序、不导出，未验证可加工。草稿或已核方案须另行明确操作，不自动写盘。")
    layout.addWidget(scope)
    tabs = QTabWidget(objectName=_PREFIX + "Tabs")
    tabs.setUsesScrollButtons(True)
    layout.addWidget(tabs, 1)
    intake = QWidget()
    fields = QVBoxLayout(intake)
    context = _text(_PREFIX + "Context", f"当前工程 ID {guard['document_id']} · 修订 {guard['expected_revision']}")
    context.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    fields.addWidget(context)
    instructions = _text(_PREFIX + "Instructions",
                         "粘贴已核对的两道配方参数 JSON。可先由 MCP 的 prepare_engraving_recipe_pair 准备，再粘贴返回的 handoff_json。"
                         "也可在「表单准备交接」从空白开始，不补参数。")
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
    copy_preset = _button("CopyPreset", "复制配方预设")
    copy_preset.setToolTip("仅复制当前已核对的两道参数和原对象摘要，不复制刀路或设备参数。")
    buttons.addWidget(copy_preset)
    buttons.addStretch(1)
    fields.addLayout(buttons)
    tabs.addTab(intake, "配方交接")
    close = _button("Close", "关闭")
    layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
    generation, tab_epoch, prepared, rebound, running = 0, 0, None, None, False
    reviewed_trial, split_batch_hash = None, None

    def owned():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing
                and commands.guard() == guard and doc.selection_epoch == selection_epoch)

    def current():
        return (owned() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def review_page(snapshot, operation_index, offset, limit, digest):
        ticket = generation, tab_epoch
        split = _includes(prepared, SPLIT_CONVEX_PAIR_KIND)
        try:
            result = commands._page_engraving_recipe_pair(snapshot, operation_index, offset, limit, digest)
            if not split:
                return result
            if ticket[0] != generation or not current():
                return None
            if ticket[1] != tab_epoch:
                raise WorkbenchError("PREVIEW_MISMATCH", "等待分层分页时已切换复核页面。")
            # Compare the returned wire page to the already checked typed
            # actions, not to a second calculation or a reinterpreted geometry.
            paths, summary = snapshot
            return _checked_pair_page(result, summary, paths[operation_index], operation_index, offset, limit)
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError, IndexError) as error:
            if not split:
                raise
            if ticket[0] == generation and current():
                invalidate()
                tabs.setCurrentIndex(0)
                message = str(error) if isinstance(error, WorkbenchError) else "分层分页数据不完整。"
                status.setText(f"整组未显示：{message} 请重新核对交接。")
                refresh()
            return None

    review = _PairReview(current, review_page)
    check_eng = _button("EngInspect", "查看 ENG 写出缺项…")
    review.layout().addWidget(check_eng, alignment=Qt.AlignmentFlag.AlignLeft)
    open_samples = _button("SplitConvexSamples", "复核两道样点…")
    open_samples.hide()
    review.layout().addWidget(open_samples, alignment=Qt.AlignmentFlag.AlignLeft)
    tabs.addTab(review, "逐道复核")
    eng_view = QWidget()
    eng_layout = QVBoxLayout(eng_view)
    eng_status = _text(_PREFIX + "EngStatus")
    eng_layout.addWidget(eng_status)
    eng_report = QPlainTextEdit(objectName=_PREFIX + "EngReport", readOnly=True)
    eng_report.setAccessibleName("写出缺项、两道原来源与动作示例")
    eng_layout.addWidget(eng_report, 1)
    tabs.addTab(eng_view, "ENG 缺项（只读）")

    preset_view = QWidget()
    preset_layout = QVBoxLayout(preset_view)
    preset_layout.addWidget(_text(_PREFIX + "PresetInstructions",
        "手工粘贴曾复制的预设文本。先按当前工程重新绑定原对象和几何，再选择是否替换交接框；"
        "之后仍须另点核对和试算。不会读取文件、替换对象或应用角色。"))
    preset_input = QPlainTextEdit(objectName=_PREFIX + "PresetInput")
    preset_input.setAccessibleName("两道离线配方预设文本")
    preset_input.setPlaceholderText("在此手工粘贴配方预设 JSON，不粘贴文件路径或既有交接 JSON。")
    preset_layout.addWidget(preset_input, 1)
    preset_status = _text(_PREFIX + "PresetStatus")
    preset_layout.addWidget(preset_status)
    preset_report = QPlainTextEdit(objectName=_PREFIX + "PresetReport", readOnly=True)
    preset_report.setAccessibleName("重绑后每道配方的核对结果及缺项")
    preset_report.setMaximumHeight(140)
    preset_layout.addWidget(preset_report)
    preset_actions = QHBoxLayout()
    rebind_preset = _button("RebindPreset", "重新绑定预设")
    load_rebound = _button("LoadRebound", "载入新交接（替换原文本）")
    preset_actions.addWidget(rebind_preset)
    preset_actions.addWidget(load_rebound)
    preset_actions.addStretch(1)
    preset_layout.addLayout(preset_actions)
    preset_tab = tabs.addTab(preset_view, "配方预设")

    draft_view = QWidget()
    draft_layout = QVBoxLayout(draft_view)
    draft_layout.addWidget(_text(_PREFIX + "DraftInstructions",
        "先读取当前工程草稿。存入或替换前，先到「配方交接」核对当前两道配方，再手填名称。"
        "这些操作只修改工程内存，可撤销；需用普通「保存」或「另存为」才写入文件。"))
    draft_inspect = _button("DraftInspect", "读取工程草稿")
    draft_layout.addWidget(draft_inspect, alignment=Qt.AlignmentFlag.AlignLeft)
    draft_report = QPlainTextEdit(objectName=_PREFIX + "DraftReport", readOnly=True)
    draft_report.setAccessibleName("当前工程草稿、原身份摘要和来源状态")
    draft_layout.addWidget(draft_report, 1)
    draft_name = QLineEdit(objectName=_PREFIX + "DraftName")
    draft_name.setAccessibleName("要存入或替换的离线配方草稿名称")
    draft_name.setPlaceholderText("手填草稿名称（不是文件路径）")
    draft_name.setMaxLength(PROJECT_DRAFT_NAME_LIMIT)
    draft_layout.addWidget(draft_name)
    draft_status = _text(_PREFIX + "DraftStatus")
    draft_layout.addWidget(draft_status)
    draft_actions = QHBoxLayout()
    draft_store = _button("DraftStore", "存入工程内存")
    draft_replace = _button("DraftReplace", "准备替换草稿")
    draft_remove = _button("DraftRemove", "准备移除草稿")
    draft_rebind = _button("DraftRebind", "重新绑定草稿")
    draft_load = _button("DraftLoad", "载入新交接（替换原文本）")
    for item in (draft_store, draft_replace, draft_remove, draft_rebind, draft_load):
        draft_actions.addWidget(item)
    draft_actions.addStretch(1)
    draft_layout.addLayout(draft_actions)
    draft_confirmation = QHBoxLayout()
    draft_confirm = _button("DraftConfirm", "确认更改")
    draft_cancel = _button("DraftCancel", "取消更改")
    draft_confirmation.addWidget(draft_confirm)
    draft_confirmation.addWidget(draft_cancel)
    draft_confirmation.addStretch(1)
    draft_layout.addLayout(draft_confirmation)
    draft_tab = tabs.addTab(draft_view, "工程配方草稿")
    draft_seen = draft_pending = draft_rebound = None
    draft_epoch = 0
    plan_panes = {}

    def plan_busy():
        return any(pane.busy for pane in plan_panes.values())

    def plan_active(pane):
        return (current() and not running and tabs.currentWidget() is pane
                and not any(other.busy for other in plan_panes.values() if other is not pane))

    def split_builder_edit():
        if _includes(prepared, SPLIT_CONVEX_PAIR_KIND):
            invalidate()
            refresh()

    builder = PairRecipeBuilder(commands, guard,
                                lambda panel: current() and not running and not plan_busy() and tabs.currentWidget() is panel,
                                lambda text: load_handoff(text, builder_tab), split_builder_edit)
    builder_tab = tabs.addTab(builder, "表单准备交接")

    def trial_for_plan():
        if (reviewed_trial is not None and prepared is reviewed_trial[0]
                and review.snapshot is reviewed_trial[1] and current()):
            return reviewed_trial
        return None

    def committed_here(result):
        return (isValid(window) and isValid(dialog) and window._operation_form is dialog and dialog.isVisible()
                and window.isVisible() and not dialog.isMinimized() and not window.isMinimized()
                and commands.document is doc and doc.drawing is not drawing
                and result["document_id"] == doc.id and result["revision"] == doc.revision
                and doc.revision == guard["expected_revision"] + 1)

    plan = _SavedPairPlan(commands, guard, plan_active, trial_for_plan, lambda: refresh(), committed_here)
    plan_panes[tabs.addTab(plan, "工程已核方案")] = plan
    mixed_plan = _SavedPairPlan(commands, guard, plan_active, trial_for_plan, lambda: refresh(), committed_here,
                               variant=mixed_recipe_pair_plan.VARIANT)
    plan_panes[tabs.addTab(mixed_plan, "混合双岛已核方案")] = mixed_plan
    split_plan = _SavedPairPlan(commands, guard, plan_active, trial_for_plan, lambda: refresh(), committed_here,
                               variant=split_convex_recipe_pair_plan.VARIANT)
    plan_panes[tabs.addTab(split_plan, "斜凸双道已核方案")] = split_plan

    def split_points_current(frozen):
        return (current() and not running and not plan_busy() and tabs.currentIndex() == split_points_tab
                and not split_points_view.isHidden() and tabs.isTabEnabled(split_points_tab)
                and split_batch_hash is not None and _includes(prepared, SPLIT_CONVEX_PAIR_KIND)
                and reviewed_trial is not None and reviewed_trial[0] is prepared
                and review.snapshot is reviewed_trial[1] is frozen)

    def split_points_binding():
        if reviewed_trial is None or not split_points_current(reviewed_trial[1]):
            raise WorkbenchError("PREVIEW_MISMATCH", "当前临时两道样点不再绑定原试算。")
        return reviewed_trial[0], split_batch_hash

    def split_points_failed(message):
        invalidate()
        tabs.setCurrentIndex(0)
        status.setText(f"原两道试算已清除：{message} 请重新核对交接。")
        refresh()

    split_points = SplitConvexRecipePairProbePanel(commands, split_points_current, split_points_binding, split_points_failed)
    split_points_view = QScrollArea(objectName=_PREFIX + "SplitConvexSamplesScroll", widgetResizable=True)
    split_points_view.setWidget(split_points)
    split_points_tab = tabs.addTab(split_points_view, "斜凸双道样点")
    tabs.setTabVisible(split_points_tab, False)

    def clear_split_points():
        nonlocal split_batch_hash
        split_batch_hash = None
        open_samples.hide()
        open_samples.setEnabled(False)
        split_points.clear_binding()
        tabs.setTabVisible(split_points_tab, False)
        tabs.setTabEnabled(split_points_tab, False)

    def enter_split_points():
        if reviewed_trial is None or not split_points_current(reviewed_trial[1]):
            return
        snapshot, digest = reviewed_trial[1], split_batch_hash
        ticket = generation, tab_epoch
        try:
            commands._page_engraving_recipe_pair(snapshot, 0, 0, 1, digest)
            if ticket == (generation, tab_epoch) and split_points_current(snapshot):
                split_points.install(snapshot)
        except (WorkbenchError, KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
            if ticket == (generation, tab_epoch) and split_points_current(snapshot):
                message = str(error) if isinstance(error, WorkbenchError) else "两道试算的来源或动作不完整。"
                split_points_failed(message)

    def sync_draft(enabled):
        active = enabled and tabs.currentIndex() == draft_tab
        seen = draft_seen is not None
        occupied = seen and draft_seen["draft"] is not None
        try:
            project_draft_name(draft_name.text())
            named = True
        except WorkbenchError:
            named = False
        change = draft_pending is not None
        draft_name.setEnabled(active)
        draft_inspect.setEnabled(active and not change)
        can_use_prepared = prepared is not None and not _temporary_trial(prepared)
        draft_store.setEnabled(active and seen and not occupied and can_use_prepared and named and not change)
        draft_replace.setEnabled(active and occupied and can_use_prepared and named and not change)
        draft_remove.setEnabled(active and occupied and not change)
        draft_rebind.setEnabled(active and occupied and draft_seen["status"] == "ready_to_rebind" and not change)
        draft_load.setEnabled(active and draft_rebound is not None and not change)
        for item in (draft_confirm, draft_cancel):
            item.setVisible(change)
            item.setEnabled(active and change)

    def clear_draft():
        nonlocal draft_seen, draft_pending, draft_rebound, draft_epoch
        draft_epoch += 1
        draft_seen = draft_pending = draft_rebound = None
        draft_status.clear()
        draft_report.clear()
        sync_draft(False)

    def clear_eng():
        check_eng.setEnabled(False)
        eng_status.clear()
        eng_report.clear()
        tabs.setTabEnabled(2, False)

    def invalidate(*_):
        nonlocal generation, prepared, rebound, reviewed_trial
        generation += 1
        prepared = rebound = reviewed_trial = None
        if isValid(dialog):
            clear_draft()
            for pane in plan_panes.values():
                pane.clear()
            clear_eng()
            clear_split_points()
            builder.invalidate()
            review.clear()
            tabs.setTabEnabled(1, False)
            status.clear()
            preset_status.clear()
            preset_report.clear()
            preset_report.hide()
            calculate.setEnabled(False)
            copy_preset.setEnabled(False)
            load_rebound.setEnabled(False)

    def retire():
        invalidate()
        if isValid(inspect):
            inspect.setEnabled(False)
            rebind_preset.setEnabled(False)
            notice = "当前工程、修订或选区已变化。请关闭并重新打开此命令。"
            status.setText(notice)
            preset_status.setText(notice)
            draft_status.setText(notice)
            for pane in plan_panes.values():
                pane.status.setText(notice)
            builder.retire()

    def refresh():
        if isValid(dialog):
            enabled = owned() and not running and not plan_busy()
            inspect.setEnabled(enabled)
            calculate.setEnabled(enabled and prepared is not None)
            copy_preset.setEnabled(enabled and prepared is not None and not _temporary_trial(prepared))
            rebind_preset.setEnabled(enabled and bool(preset_input.toPlainText().strip()))
            load_rebound.setEnabled(enabled and rebound is not None)
            check_eng.setEnabled(enabled and prepared is not None and not _temporary_trial(prepared) and review.snapshot is not None)
            open_samples.setEnabled(enabled and split_batch_hash is not None and reviewed_trial is not None
                                    and review.snapshot is reviewed_trial[1])
            split_points.sync()
            sync_draft(enabled and current())
            for pane in plan_panes.values():
                pane.sync()
            builder.sync()

    def inspect_request():
        nonlocal prepared, running
        if running or plan_busy() or not current():
            return
        invalidate()
        ticket = generation, tab_epoch
        split = False
        running = True
        refresh()

        def still_inspecting():
            return (ticket[0] == generation and current()
                    and (not split or (ticket[1] == tab_epoch and tabs.currentIndex() == 0)))

        try:
            settings = _request(payload.toPlainText())
            if any(settings[key] != value for key, value in guard.items()):
                raise ValueError("JSON 的工程 ID 或修订不是该窗口的当前值。")
            requests = settings["operations"]
            commands._check_engraving_recipe_pair_requests(requests, allow_mixed=True, allow_split_convex=True)
            split = _includes(settings, SPLIT_CONVEX_PAIR_KIND)
            if split:
                if not still_inspecting():
                    return
                raw = [{key: value for key, value in row.items() if key not in {"region_hash", "recipe_hash"}}
                       for row in requests]
                checked = commands.prepare_engraving_recipe_pair(settings["assignments"], raw, **guard)
                if not still_inspecting():
                    return
                if checked["handoff"] != settings:
                    status.setText((_preset_report_text(checked) if checked["status"] != "ready_for_preview" else
                                    "原线、顺序、方向或配方摘要不符，请重新准备并载入交接。") + "\n未计算任何刀路。")
                    return
                prepared = settings
                status.setText("两份配方及摘要已核对，尚未计算刀路。斜凸原 LINE 组合仅供临时复核，请另点试算。")
                return
            base = {k: settings[k] for k in _INPUT_FIELDS if k != "operations"}
            messages = []
            for index, row in enumerate(requests):
                if not still_inspecting():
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
            if not still_inspecting():
                return
            if messages:
                status.setText("\n".join(messages) + "\n未计算任何刀路。")
            else:
                prepared = settings
                status.setText("两份配方及摘要已核对，尚未计算刀路。请另点试算。")
        except (ValueError, WorkbenchError) as error:
            if still_inspecting():
                status.setText(f"未核对交接：{error}")
        finally:
            running = False
            refresh()

    def copy_checked_preset():
        nonlocal running
        settings = prepared
        if running or plan_busy() or settings is None or _temporary_trial(settings) or not current() or tabs.currentIndex() != 0:
            return
        ticket = generation, tab_epoch

        def still_checked():
            return ticket == (generation, tab_epoch) and prepared is settings and current() and tabs.currentIndex() == 0

        running = True
        refresh()
        try:
            if not still_checked():
                return
            preset = commands.capture_engraving_recipe_pair_preset(settings, **guard)
            if not still_checked():
                return
            clipboard = QApplication.clipboard()
            if not still_checked():
                return
            if clipboard is None:
                status.setText("未能复制预设：剪贴板不可用。")
            else:
                clipboard.setText(preset["preset_json"])
                if still_checked():
                    status.setText("已复制配方预设。仅有核对参数及原对象摘要，不包含刀路、进给或转速。")
        except WorkbenchError as error:
            if still_checked():
                invalidate()
                status.setText(f"未复制预设 [{error.code}]：{error}")
        finally:
            running = False
            refresh()

    def rebind_from_text():
        nonlocal rebound, running
        if running or plan_busy() or not current() or tabs.currentIndex() != preset_tab:
            return
        text = preset_input.toPlainText()
        if not text.strip():
            return
        invalidate()
        ticket = generation, tab_epoch

        def still_rebinding():
            return ticket == (generation, tab_epoch) and current() and tabs.currentIndex() == preset_tab

        running = True
        refresh()
        try:
            if not still_rebinding():
                return
            report = commands.rebind_engraving_recipe_pair_preset(text, **guard)
            if not still_rebinding():
                return
            preset_report.setPlainText(_preset_report_text(report))
            preset_report.show()
            if not still_rebinding():
                return
            if report["status"] == "ready_for_preview":
                rebound = report["handoff_json"]
                preset_status.setText("已匹配当前图纸并生成新交接。可另点载入；尚未核对交接或计算刀路。")
            else:
                preset_status.setText("当前有缺项或核对未通过，未生成可载入的交接，未计算刀路。")
        except WorkbenchError as error:
            if still_rebinding():
                preset_status.setText(f"未重新绑定预设 [{error.code}]：{error}")
        finally:
            running = False
            refresh()

    def load_handoff(text, tab):
        nonlocal running
        if running or plan_busy() or text is None or not current() or tabs.currentIndex() != tab:
            return
        running = True
        try:
            invalidate()
            ticket = generation, tab_epoch
            if not current() or tabs.currentIndex() != tab:
                return
            # This explicitly replaces the handoff text; no auto-inspect or calculation.
            with QSignalBlocker(payload):
                payload.setPlainText(text)
            if ticket != (generation, tab_epoch) or not current() or tabs.currentIndex() != tab:
                return
            tabs.setCurrentIndex(0)
            if current() and tabs.currentIndex() == 0 and generation == ticket[0]:
                payload.setFocus()
                status.setText("已载入新交接。请先点「核对交接」，再另点试算。")
        finally:
            running = False
            refresh()

    def draft_ticket():
        return generation, tab_epoch, draft_epoch

    def still_draft(ticket):
        return ticket == draft_ticket() and current() and tabs.currentIndex() == draft_tab

    def match_draft_result(result):
        return result["document_id"] == guard["document_id"] and result["revision"] == guard["expected_revision"]

    def read_project_draft():
        nonlocal draft_seen, running
        if running or plan_busy() or not still_draft(draft_ticket()) or not draft_inspect.isEnabled():
            return
        clear_draft()
        ticket = draft_ticket()
        running = True
        refresh()
        try:
            result = commands.inspect_project_recipe_pair_draft(**guard)
            if not still_draft(ticket):
                return
            if not match_draft_result(result):
                raise WorkbenchError("STALE_DOCUMENT", "返回的草稿状态不属于当前工程修订。")
            draft_seen = result
            draft_report.setPlainText(_project_draft_report_text(result))
            draft_status.setText("已读取工程当前记录，未改动、未试算或写盘。")
        except WorkbenchError as error:
            if still_draft(ticket):
                draft_status.setText(f"未读取工程草稿 [{error.code}]：{error}")
        finally:
            running = False
            refresh()

    def project_draft_input_changed():
        nonlocal draft_epoch, draft_pending, draft_rebound
        draft_epoch += 1
        draft_pending = draft_rebound = None
        draft_status.clear()
        if draft_seen is not None:
            draft_report.setPlainText(_project_draft_report_text(draft_seen))
        refresh()

    def prepare_project_draft_change(mode):
        nonlocal draft_pending, draft_rebound
        button = draft_replace if mode == "replace" else draft_remove
        if running or plan_busy() or not still_draft(draft_ticket()) or not button.isEnabled():
            return
        draft_pending, draft_rebound = (mode, draft_seen), None
        name = draft_seen["draft"]["name"]
        intent = "替换" if mode == "replace" else "移除"
        draft_confirm.setText(f"确认在内存{intent}")
        draft_status.setText(f"待确认：{intent}已读取的草稿「{name}」。不会写盘。")
        refresh()

    def write_project_draft(mode):
        nonlocal running
        # Create has its own explicit button; changing an existing record is a
        # distinct two-click action scoped to the exact previously read record.
        ticket, seen, settings = draft_ticket(), draft_seen, prepared
        if running or plan_busy() or seen is None or not still_draft(ticket):
            return
        if mode == "store":
            if not draft_store.isEnabled():
                return
        elif not draft_confirm.isEnabled() or not draft_pending or draft_pending[0] != mode or draft_pending[1] is not seen:
            return
        running = True
        refresh()
        try:
            record = seen["draft"]
            if mode == "remove":
                result = commands.remove_project_recipe_pair_draft(record["id"], record["record_hash"], **guard)
                action = "移除"
            else:
                name = draft_name.text()
                captured = commands.capture_engraving_recipe_pair_preset(settings, **guard)
                if not still_draft(ticket) or draft_seen is not seen or prepared is not settings:
                    return
                replace_guard = {"expected_draft_id": record["id"], "expected_record_hash": record["record_hash"]} if record else {}
                result = commands.store_project_recipe_pair_draft(
                    name, settings, captured["preset"]["preset_hash"], **guard, **replace_guard,
                )
                action = "替换" if mode == "replace" else "存入"
            if result["changed"]:
                # The normal Document notification has retired this form. An
                # outcome may be shown, but never establish new live ownership.
                if committed_here(result):
                    draft_status.setText(f"已在工程内存{action}草稿，未写盘。请用普通保存；继续复核请关闭并重开本窗口。")
            elif still_draft(ticket):
                project_draft_input_changed()
                draft_status.setText("名称和声明未变化，未新增修改或写盘。")
        except WorkbenchError as error:
            if still_draft(ticket):
                clear_draft()
                draft_status.setText(f"未更改工程草稿 [{error.code}]：{error}。请重新读取。")
        finally:
            running = False
            refresh()

    def rebind_project_draft():
        nonlocal draft_rebound, running
        ticket, seen = draft_ticket(), draft_seen
        if running or plan_busy() or seen is None or not still_draft(ticket) or not draft_rebind.isEnabled():
            return
        draft_rebound = None
        draft_report.setPlainText(_project_draft_report_text(seen))
        running = True
        refresh()
        try:
            record = seen["draft"]
            result = commands.rebind_project_recipe_pair_draft(record["id"], record["record_hash"], **guard)
            if not still_draft(ticket) or draft_seen is not seen:
                return
            if (not match_draft_result(result) or result["draft_id"] != record["id"]
                    or result["record_hash"] != record["record_hash"]):
                raise WorkbenchError("STALE_PROJECT_RECIPE_DRAFT", "重绑结果不属于当前已读取的草稿。")
            draft_report.appendPlainText("\n" + _preset_report_text(result))
            if result["status"] == "ready_for_preview":
                draft_rebound = result["handoff_json"]
                draft_status.setText("已重绑，尚未核对或试算。另点载入才替换交接文本。")
            else:
                draft_status.setText("未得到完整的新交接，尚未试算。")
        except WorkbenchError as error:
            if still_draft(ticket):
                clear_draft()
                draft_status.setText(f"未重绑工程草稿 [{error.code}]：{error}。请重新读取。")
        finally:
            running = False
            refresh()

    def input_changed():
        invalidate()
        refresh()

    def tab_changed(index):
        nonlocal tab_epoch, draft_pending, draft_rebound
        tab_epoch += 1
        if index == split_points_tab:
            enter_split_points()
            if tabs.currentIndex() != index:
                return
        else:
            split_points.clear_binding()
        if index == builder_tab:
            builder.enter()
        else:
            builder.invalidate()
            builder.sync()
        if index != draft_tab and (draft_pending is not None or draft_rebound is not None):
            draft_pending = draft_rebound = None
            draft_status.setText("已离开草稿页。未确认或未载入的结果已清除。")
            if draft_seen is not None:
                draft_report.setPlainText(_project_draft_report_text(draft_seen))
        sync_draft(owned() and not running and not plan_busy() and current())
        for pane_index, pane in plan_panes.items():
            if index != pane_index:
                pane.clear()
            pane.sync()

    def compute():
        nonlocal running, prepared, reviewed_trial, split_batch_hash
        if running or plan_busy() or prepared is None or not current():
            return
        settings = prepared
        split = _includes(settings, SPLIT_CONVEX_PAIR_KIND)
        if split and tabs.currentIndex() != 0:
            return
        reviewed_trial = None
        running = True
        refresh()
        clear_eng()
        clear_split_points()
        review.clear()
        tabs.setTabEnabled(1, False)
        ticket = generation, tab_epoch

        def still_calculating():
            return (ticket[0] == generation and prepared is settings and current()
                    and (not split or (ticket[1] == tab_epoch and tabs.currentIndex() == 0)))

        try:
            snapshot = commands._engraving_recipe_pair_snapshot(**settings)
            if not still_calculating():
                return
            if split:
                summary = snapshot[1]
                requests, lanes = settings["operations"], summary["operations"]
                if (summary.get("scope") != "offline_engraving_recipe_pair" or summary.get("document_id") != doc.id
                        or summary.get("revision") != doc.revision or summary.get("draft_hash") != settings["draft_hash"]
                        or len(lanes) != len(requests) or not valid_record_hash(summary.get("batch_hash"))
                        or any(lane["kind"] != row["kind"] or lane["recipe_hash"] != row["recipe_hash"] or (
                            row["kind"] == SPLIT_CONVEX_PAIR_KIND and (
                                lane["source_edges"] != row["edges"] or lane["region_hash"] != row["region_hash"]))
                            for lane, row in zip(lanes, requests, strict=True))):
                    raise WorkbenchError("PREVIEW_MISMATCH", "整组动作不属于当前工程、角色、原 LINE 或两道顺序。")
            review.install(snapshot)
            if not still_calculating() or review.snapshot is not snapshot:
                return
            reviewed_trial = (settings, snapshot)
            if split:
                split_batch_hash = snapshot[1]["batch_hash"]
                tabs.setTabEnabled(split_points_tab, True)
                tabs.setTabVisible(split_points_tab, True)
                open_samples.show()
            tabs.setTabEnabled(1, True)
            tabs.setCurrentIndex(1)
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError, IndexError) as error:
            if not split and not isinstance(error, WorkbenchError):
                raise
            if still_calculating():
                invalidate()
                message = str(error) if isinstance(error, WorkbenchError) else "两道冻结结果不完整。"
                status.setText(f"整组未生成：{message} 请重新核对交接。")
        finally:
            running = False
            refresh()

    def diagnose_eng():
        nonlocal running
        snapshot, settings = review.snapshot, prepared
        if running or plan_busy() or snapshot is None or settings is None or _temporary_trial(settings) or not current() or tabs.currentIndex() != 1:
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
    watcher = _PairReviewVisibility(dialog, window, invalidate, refresh)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    payload.textChanged.connect(input_changed)
    preset_input.textChanged.connect(input_changed)
    tabs.currentChanged.connect(tab_changed)
    copy_preset.clicked.connect(copy_checked_preset)
    rebind_preset.clicked.connect(rebind_from_text)
    load_rebound.clicked.connect(lambda: load_handoff(rebound, preset_tab))
    draft_name.textChanged.connect(project_draft_input_changed)
    draft_inspect.clicked.connect(read_project_draft)
    draft_store.clicked.connect(lambda: write_project_draft("store"))
    draft_replace.clicked.connect(lambda: prepare_project_draft_change("replace"))
    draft_remove.clicked.connect(lambda: prepare_project_draft_change("remove"))
    draft_confirm.clicked.connect(lambda: write_project_draft(draft_pending[0]) if draft_pending else None)
    draft_cancel.clicked.connect(project_draft_input_changed)
    draft_rebind.clicked.connect(rebind_project_draft)
    draft_load.clicked.connect(lambda: load_handoff(draft_rebound, draft_tab) if draft_load.isEnabled() else None)
    inspect.clicked.connect(inspect_request)
    calculate.clicked.connect(compute)
    check_eng.clicked.connect(diagnose_eng)
    open_samples.clicked.connect(lambda: tabs.setCurrentIndex(split_points_tab) if open_samples.isEnabled() else None)
    close.clicked.connect(dialog.reject)
    invalidate()
    dialog.open()
    refresh()
