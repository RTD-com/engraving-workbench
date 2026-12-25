"""A display-only S22 point view for the current S21 named R12 trace page."""

from copy import deepcopy
from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from . import cam, planar_playback, r12_trace_probe
from .document import WorkbenchError
from .nominal_point_table import fill_point_table, point_table
from .r12_source_panel import _error
from .r12_trace_panel import _action_text, _nonexecuting
from .rectangular_island_probe_panel import _points
from .relief_finishing_panel import _text

_PREFIX = "r12TracePoints"


def _frame_title(frame):
    layer = frame["layer_index"]
    return "原料顶（切削前）" if layer is None else f"第 {layer + 1} 层结束"


def _checked_report(report, page, points):
    """Bind the presentation to the already reviewed S21 page and explicit XY."""
    try:
        expected = {key: page[key] for key in ("document_id", "revision", "plan_id", "name", "record_hash",
                                               "operation_id", "r12_source", "source_preview_scope",
                                               "stock", "tool", "frame")}
        expected.update(scope=r12_trace_probe.SCOPE, schema_version=1, units="mm", point_count=len(points),
                        source_review_hash=page["review_hash"], source_model_hash=page["s17_model_hash"],
                        safety_z_mm=page["parameters"]["safety_z_mm"], evaluated_motion="cut_only",
                        model="conservative_nominal_flat_end_cut_point_samples")
        frames, actions = report["frames"], report["cut_actions"]
        total = page["step_count"]
        if (any(report.get(k) != v for k, v in expected.items()) or not _nonexecuting(report)
                or any(report.get(k) is not False for k in ("coverage_verified", "physical_verified"))
                or type(frames) is not list or not 2 <= len(frames) <= planar_playback.MAX_LAYERS + 1
                or report["frame_count"] != len(frames) or type(actions) is not list or len(actions) > total):
            raise ValueError("样点报告不属于当前摘要、工件系或复算动作。")

        members = page["r12_source"]["members"]
        ordinals = {row["entity_id"]: row["ordinal"] for row in members}
        shown = {row["index"]: row for row in page["steps"]}
        cuts, spans = {}, []
        for row in actions:
            index, path = row["index"], row["path_ref"]
            if (type(index) is not int or not 0 <= index < total or index in cuts
                    or type(path) is not list or len(path) != 2 or any(type(n) is not int for n in path)
                    or not 0 <= path[0] < len(frames) - 1 or not 0 <= path[1] < len(members)):
                raise ValueError("见证动作不在本次工序和层内。")
            original = members[path[1]]
            if ((row["entity_id"], row["ordinal"], row["original_type"])
                    != (original["entity_id"], original["ordinal"], original["original_type"])
                    or row["motion"] != "cut"
                    or (index in shown and shown[index] !=
                        {key: value for key, value in row.items() if key not in ("ordinal", "original_type")})):
                raise ValueError("见证不是本次实际切段或所属原 R12 对象。")
            xyz = [row[key] for key in ("start_mm", "end_mm")]
            if row["type"] == "arc":
                xyz.append(row["center_mm"])
            if any(type(p) is not list or len(p) != 3
                   or any(type(n) not in (int, float) or not isfinite(n) for n in p) for p in xyz):
                raise ValueError("见证工件坐标无效。")
            cuts[index] = _action_text(row, ordinals) + f"\n原件 {row['original_type']} · ID {row['entity_id']}"

        end, refs = -1, set()
        for i, frame in enumerate(frames):
            samples = frame["samples"]
            if (frame["frame_index"] != i or frame["layer_index"] != (i - 1 if i else None)
                    or [row["xy_mm"] for row in samples] != points):
                raise ValueError("帧顺序或样点坐标不一致。")
            first, last = frame["first_action_index"], frame["last_action_index"]
            if i:
                if type(first) is not int or type(last) is not int or not first == end + 1 <= last < total:
                    raise ValueError("结束帧不对应本次连续的动作范围。")
                end = last
                spans.append((first, last))
            elif first is not None or last is not None:
                raise ValueError("料顶初始帧不能引用切段。")
            if any(frame[label + "_count"] != sum(row["status"] == label for row in samples)
                   for label in ("unreached", "contact_only", "lowered")):
                raise ValueError("本帧样点状态统计不一致。")
            for j, sample in enumerate(samples):
                z, state = sample["z_mm"], sample["status"]
                touch, lowering = sample["first_contact_action_index"], sample["last_lowering_action_index"]
                valid = (
                    (state == "unreached" and z == 0 and touch is None and lowering is None)
                    or (state == "contact_only" and z == 0 and touch is not None and lowering is None)
                    or (state == "lowered" and z < 0 and touch is not None and lowering is not None
                        and touch <= lowering)
                )
                if (sample["index"] != j or type(z) not in (int, float) or not isfinite(z) or not valid
                        or any(type(k) is not int or k not in cuts or k > end
                               for k in (touch, lowering) if k is not None)):
                    raise ValueError("样点状态或首触／末降见证不一致。")
                refs.update(k for k in (touch, lowering) if k is not None)
        if (end + 1 != total or refs != cuts.keys()
                or any(not spans[row["path_ref"][0]][0] <= row["index"] <= spans[row["path_ref"][0]][1]
                       for row in actions)
                or report["probe_hash"] != cam.canonical_digest({k: v for k, v in report.items() if k != "probe_hash"})):
            raise ValueError("样点复核不包含本次完整动作或摘要不符。")
        return cuts
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "样点、复算摘要或原切段见证不一致，不显示结果。") from error


class R12TracePointsPanel(QWidget):
    def __init__(self, context, active, parent):
        super().__init__(parent, objectName=_PREFIX + "Panel")
        self._context, self._active = context, active
        self._page = self._report = None
        self._cuts = {}
        self._epoch = 0
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self._source = _text(_PREFIX + "Source")
        layout.addWidget(self._source)
        layout.addWidget(_text(_PREFIX + "Scope", "只核所填样点的实际定深切段，不计进退刀和虚拟空移。"
                               "未获触达证据不代表实物未切；不证明覆盖、实际去料或上机。"))
        self.input = QPlainTextEdit(objectName=_PREFIX + "Input")
        self.input.setAccessibleName("明确的工件 XY 样点，每行一点，毫米")
        self.input.setPlaceholderText("每行一个工件 X, Y（mm），1–16 点，无默认。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(60)
        layout.addWidget(self.input)
        self.inspect = QPushButton("复核已填样点（只读）", objectName=_PREFIX + "Inspect")
        self.inspect.setAutoDefault(False)
        self.inspect.setDefault(False)
        layout.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = _text(_PREFIX + "Status")
        layout.addWidget(self.status)
        self.frame = QComboBox(objectName=_PREFIX + "Frame")
        self.frame.setAccessibleName("明确选择料顶或指定层结束帧")
        layout.addWidget(self.frame)
        self.table = point_table(_PREFIX + "Table")
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit(objectName=_PREFIX + "Detail")
        self.detail.setAccessibleName("选中样点的实际切段见证和原序")
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setMaximumHeight(90)
        layout.addWidget(self.detail)

        self.input.textChanged.connect(self._clear_result)
        self.inspect.clicked.connect(self._compute)
        self.frame.currentIndexChanged.connect(self._show_frame)
        self.table.currentCellChanged.connect(self._locate)
        self.clear_view()

    def _current(self):
        return (self._page is not None and isValid(self) and self.isVisible()
                and self._context.active() and self._active(self._page))

    def sync(self):
        if isValid(self):
            enabled = self._current() and not self._busy
            self.input.setEnabled(enabled)
            self.inspect.setEnabled(enabled and bool(self.input.toPlainText().strip()))
            self.frame.setEnabled(enabled and self._report is not None)
            self.table.setEnabled(enabled and self._report is not None)

    def bind(self, page):
        if not isValid(self) or self._page is page:
            return
        self._page = page
        self._source.clear()
        if page is not None:
            frame = page["frame"]
            x, y = frame["origin_drawing_xy_mm"]
            self._source.setText(f"工件系 {frame['frame_id']} · 图纸原点 ({x}, {y}) mm，XY 同向；Z=0 为毛坯顶。")
            self._source.setToolTip(page["review_hash"])
        else:
            self._source.setToolTip("")
        self.clear_view()

    def clear_view(self, *_):
        if isValid(self):
            with QSignalBlocker(self.input):
                self.input.clear()
        self._clear_result()

    def _clear_result(self, *_):
        self._epoch += 1
        self._report = None
        self._cuts = {}
        if isValid(self):
            with QSignalBlocker(self.frame):
                self.frame.clear()
                self.frame.addItem("请选择已复核的帧", None)
            fill_point_table(self.table, [])
            self.detail.clear()
            self.status.setText("请手填工件样点，再明确复核。" if self._page else "先复算当前具名声明。")
            self.sync()

    def _compute(self):
        if self._busy or not self._current() or not self.inspect.isEnabled():
            return
        page = self._page
        self._busy = True
        started = self._epoch + 1

        def current():
            return self._epoch == started and self._page is page and self._current()

        try:
            self._clear_result()
            if not current():
                return
            coordinates = _points(self.input.toPlainText(), max_count=r12_trace_probe.MAX_POINTS, exact_integers=True)
            args = {key: page[key] for key in ("plan_id", "name", "record_hash", "review_hash")}
            reply = self._context.commands.inspect_project_r12_trace_plan_points(
                **args, **self._context.guard, points_work_xy_mm=deepcopy(coordinates))
            if not current():
                return
            cuts = _checked_report(reply, page, coordinates)
            if not current():
                return
            self._cuts = cuts
            self._report = deepcopy(reply)
            with QSignalBlocker(self.frame):
                for f in reply["frames"]:
                    self.frame.addItem(_frame_title(f), f["frame_index"])
            if current():
                self.status.setText(f"已复核 {len(coordinates)} 个明确样点；请先明确选择一帧。")
        except (WorkbenchError, ValueError) as error:
            if current():
                self.status.setText(f"未复核样点：{_error(error) if isinstance(error, WorkbenchError) else str(error)}")
        finally:
            self._busy = False
            self.sync()

    def _current_frame(self):
        if self._report is None or not self._current():
            return None
        frames, i = self._report["frames"], self.frame.currentData()
        return frames[i] if type(i) is int and 0 <= i < len(frames) else None

    def _show_frame(self, *_):
        self.detail.clear()
        frame = self._current_frame()
        fill_point_table(self.table, [] if frame is None else frame["samples"])
        if frame is not None:
            self.status.setText(f"{_frame_title(frame)}：{frame['lowered_count']} 点名义高度降低，"
                                f"{frame['contact_only_count']} 点仅接触，{frame['unreached_count']} 点未获名义触达证据。"
                                "请选择一行查看见证。")
        elif self._report is not None and self._current():
            self.status.setText("请明确选择一帧。")

    def _locate(self, row, *_):
        self.detail.clear()
        frame = self._current_frame()
        if frame is None or not 0 <= row < len(frame["samples"]):
            return
        sample = frame["samples"][row]
        lines = [f"{label}：{self._cuts[sample[key]]}"
                 for label, key in (("首触", "first_contact_action_index"), ("末降", "last_lowering_action_index"))
                 if sample[key] is not None]
        self.detail.setPlainText("\n".join(lines) or "本帧未获该样点的名义触达证据；不代表实物未切。")
