"""Qt review of the same separately approved S30 CAD handoff used by MCP."""

from html import escape
import json

from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFormLayout, QHeaderView, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .chinese_edit_dxf import FORMAT, MAX_FILENAME_CHARS, geometry_problem
from .document import WorkbenchError
from .geometry import geometry_from_dict
from .relief_finishing_panel import _text

_PREFIX = "chineseTaskDxf"


def _button(suffix, caption):
    button = QPushButton(caption, objectName=_PREFIX + suffix)
    button.setAutoDefault(False)
    return button


def _view(suffix):
    widget = QPlainTextEdit(objectName=_PREFIX + suffix)
    widget.setReadOnly(True)
    widget.setTabChangesFocus(True)
    return widget


def _args(snapshot, *fields):
    return {"document_id": snapshot["document_id"], "expected_revision": snapshot["revision"],
            "expected_selection_epoch": snapshot["selection_epoch"], **{key: snapshot[key] for key in fields}}


def _proof(checked):
    lines = [f"实际版本 {checked['dxf_version']} · 模型空间 {checked['modelspace_entity_count']} 个对象",
             "图纸数值按毫米交接；文件没有内嵌单位，打开时明确选择毫米。稳定 ID 不写入文件。"]
    for row in checked["entities"]:
        geometry = json.dumps(row["geometry"], ensure_ascii=False)
        lines.append(f"#{row['modelspace_index']+1} · {row['entity_id']} · {row['layer']} · ACI {row['color']} · {geometry}")
        if arc := row.get("arc"):
            lines.append(f"  真圆弧 · XY 逆时针扫角 {arc['sweep_deg']}° · 起点 {arc['start_mm']} mm · 终点 {arc['end_mm']} mm")
        for segment in row.get("polyline_segments", ()):
            description = "直线"
            if segment["kind"] == "arc":
                direction = "逆时针" if segment["xy_direction"] == "ccw" else "顺时针"
                description = f"真圆弧 · XY {direction}有符号扫角 {segment['sweep_deg']}° · 凸度 {segment['bulge']}"
            lines.append(f"  开口多段线第 {segment['segment_index']+1} 段 · {description} · "
                         f"起点 {segment['start_mm']} mm · 终点 {segment['end_mm']} mm")
    return lines


class ChineseDxfPanel(QWidget):
    def __init__(self, host, *, whole_drawing=False):
        super().__init__(objectName="chineseBlankDrawingDxfPanel" if whole_drawing else _PREFIX + "Panel")
        self.whole_drawing = whole_drawing
        self.host, self.commands = host, host.commands
        self.source = self.preview = self.result = self._pending = None
        self.phase = None
        self._generation = self._row_generation = 0
        self._choices = []
        self._readback_fault = None
        self._rechecked = self._receipt_live = False

        self.subset = QTableWidget(objectName=_PREFIX + "Subset")
        self.subset.setColumnCount(4)
        self.subset.setHorizontalHeaderLabels(("顺序" if whole_drawing else "交接", "稳定对象 ID", "图层 / 类型", "可交接范围"))
        self.subset.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.subset.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.subset.setAlternatingRowColors(True)
        self.subset.verticalHeader().hide()
        self.subset.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.subset.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.subset.setMinimumHeight(110)
        self.filename = QLineEdit(objectName=_PREFIX + "Filename")
        self.filename.setMaxLength(MAX_FILENAME_CHARS+1)  # Keep any longer input invalid rather than silently accepting a truncation.
        self.filename.setPlaceholderText("例如：木牌 轮廓.dxf（只写新文件名）")
        self.preview_button = _button("Preview", "预检新 DXF（不写文件）")
        self.confirm_button = _button("Confirm", "明确确认并新建 DXF")
        self.read_button = _button("Read", "独立复核已写 DXF")
        self.plan_text, self.result_text = _view("Plan"), _view("Result")
        self.error = _text(_PREFIX + "Error")
        self.scope = _text(_PREFIX + "Scope")
        form = QFormLayout()
        form.addRow("新文件名（工作区根）", self.filename)
        form.addRow("格式与单位", _text(_PREFIX + "Format",
                    "DXF R12 (dxf-r12) · 图纸毫米；无内嵌单位，导入时请选择毫米。"))
        row = QHBoxLayout()
        for button in (self.preview_button, self.confirm_button, self.read_button):
            row.addWidget(button)
        if whole_drawing:
            self.cancel_button = _button("Cancel", "取消文件预检")
            self.cancel_button.clicked.connect(self.retire)
            row.addWidget(self.cancel_button)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.addWidget(self.scope)
        layout.addWidget(self.subset, 1)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.plan_text, 1)
        layout.addWidget(self.result_text, 1)
        layout.addWidget(self.error)
        self.filename.textChanged.connect(self._input_changed)
        self.preview_button.clicked.connect(self._preview)
        self.confirm_button.clicked.connect(self._confirm)
        self.read_button.clicked.connect(self._read)
        self._show_plan()
        self._show_result()

    def _command(self, verb):
        scope = "drawing" if self.whole_drawing else "edit"
        return getattr(self.commands, f"{verb}_chinese_{scope}_dxf")

    @property
    def _workflow(self):
        return self.commands._chinese_drawing_exports if self.whole_drawing else self.commands._chinese_edit_exports

    @property
    def running(self):
        return self.phase is not None

    def _active(self):
        return self.host.active() and self.host.tabs.currentWidget() is self

    def _update(self):
        if not self.host.owned():
            return
        active = (self.host.visible() and self.host.tabs.currentWidget() is self
                  and self.host.window._operation_context == self.host.window._context_stamp())
        can_use = bool(active and not self.host.edit_running and not self.running)
        ready = bool(can_use and self.source is not None)
        self.filename.setEnabled(ready)
        self.subset.setEnabled(ready)
        self.preview_button.setEnabled(ready and bool(self.filename.text()) and bool(self._checked()))
        self.confirm_button.setEnabled(ready and self.preview is not None)
        self.read_button.setEnabled(can_use and self._receipt_live)
        if self.whole_drawing:
            self.cancel_button.setEnabled(ready and self.preview is not None)

    def sync(self, result):
        changed = (self.source and self.source["result_id"]) != (result and result["result_id"])
        self.source = result
        if changed:
            self.retire(reset_inputs=True)
            self._load_subset()
        current = self.result
        live = bool(current and current["readback_status"] == "verified"
                    and (not self.whole_drawing or (result and result["result_id"] == current["result_id"]
                                                   and result["result_hash"] == current["result_hash"]))
                    and self._workflow.receipt_is_current(self.commands, current["export_id"], current["file_sha256"]))
        if live != self._receipt_live:
            self._show_result(live)
        if self.whole_drawing:
            self.scope.setText(f"当前绘制定稿 {result['revision']}：按原顺序交接本批全部 {result['entity_count']} 个直线／圆。"
                               "不使用选区或其他图元。" if result else "请先在「中文批绘制」确认并读回本批图元。绘制确认不允许写文件。")
        else:
            self.scope.setText(
                f"当前已核实定稿 {result['revision']}。只勾选想交接的对象，再为文件另行预检和确认。" if result else
                "请先在「中文编辑」明确确认并核实当前图纸结果。编辑确认并不许可写文件。")
        self._update()

    def _load_subset(self):
        self._row_generation += 1
        marker = self._row_generation
        self._choices = []
        self.subset.clearContents()
        rows = self.source["entities"] if self.source else ()
        self.subset.setRowCount(len(rows))
        for index, row in enumerate(rows):
            if self.whole_drawing:
                # No editable checkbox: the reviewed drawing receipt is the complete scope, never the selection.
                for col, text in enumerate((str(index+1), row["id"], f"{row['layer']} · {row['type']}", "本批必含")):
                    self.subset.setItem(index, col, QTableWidgetItem(text))
                continue
            entity_id, geometry = row["entity_id"], row["geometry"]
            kind = geometry["type"]
            problem = geometry_problem(geometry_from_dict(kind, geometry))
            if problem is None:
                check = QCheckBox(objectName=_PREFIX + "Choice")
                check.setProperty("entity_id", entity_id)
                check.setAccessibleName(f"明确交接对象 {entity_id}")
                check.toggled.connect(lambda checked, epoch=marker: self._choice_changed(epoch))
                self.subset.setCellWidget(index, 0, check)
                self._choices.append(check)
            for col, content in enumerate((entity_id, f"{row['layer']} · {kind}",
                                           problem or "可明确勾选"), 1):
                item = QTableWidgetItem(content)
                item.setToolTip(f"<qt>{escape(content)}</qt>")
                self.subset.setItem(index, col, item)

    def _checked(self):
        if self.whole_drawing:
            return [row["id"] for row in self.source["entities"]] if self.source is not None else []
        return [check.property("entity_id") for check in self._choices if check.isChecked()]

    def _choice_changed(self, marker):
        if marker == self._row_generation:
            self._input_changed()

    def _input_changed(self, *_):
        self.retire()

    def _dismiss(self, preview):
        if preview is not None:
            self._workflow.dismiss_preview(preview["export_preview_id"], preview["export_hash"])

    def retire(self, *, reset_inputs=False):
        self._generation += 1
        self._dismiss(self.preview)
        self._dismiss(self._pending)
        self.preview = None
        if reset_inputs:
            for widget in (self.filename, *self._choices):
                old = widget.blockSignals(True)
                try:
                    if widget is self.filename:
                        widget.clear()
                    else:
                        widget.setChecked(False)
                finally:
                    widget.blockSignals(old)
        self.error.clear()
        self._show_plan()
        self._update()

    def _plan_message(self, review):
        return ("尚无当前文件预检。预检本身不写文件。" if review is None else "\n".join([
            f"预检 · {review['filename']} · {review['bytes_planned']} 字节，未写文件",
            f"拟写文件 SHA-256：{review['planned_file_sha256']}",
            f"本次预检摘要：{review['export_hash']}", *_proof(review["format_check"])]))

    def _show_plan(self):
        self.plan_text.setPlainText(self._plan_message(self.preview))

    def _show_result(self, live=False):
        self._receipt_live = live
        actual = self.result
        if actual is None:
            self.result_text.setPlainText("未发布本窗口的 DXF 交接文件。")
            return
        lines = [f"已实际发布 · {actual['filename']} · 图纸定稿版本 {actual['revision']}"]
        if actual["readback_status"] == "verified":
            lines.append("这次独立复核通过。" if self._rechecked and not self._readback_fault else "发布时独立读回已验证。")
            if self.whole_drawing:
                lines.append(f"文件交接回执 ID：{actual['export_id']}")
            lines.append(f"真实文件 SHA-256：{actual['file_sha256']} · {actual['bytes_written']} 字节")
            if self._readback_fault:
                lines.append(f"最新复核未通过 · {self._readback_fault}")
                if self.whole_drawing:
                    lines.append("文件曾写入，但当前无法验证；以下是上一次成功读回，不是当前文件的证明。")
            if not live:
                lines.append("历史交接：当前工程结果或交接凭据已变，不能当作当前证据。")
            lines.extend(_proof(actual["readback"]))
        else:
            fault = actual["readback_error"]
            lines.append(f"暂无法读回 · {fault['code']}：{fault['message']}")
            if self.whole_drawing:
                lines.append("文件已写入，尚未验证；未删除，不会自动重试。")
            lines.append(f"拟写摘要（不是已验证的文件摘要）：{actual['planned_file_sha256']}")
        self.result_text.setPlainText("\n".join(lines))

    def _preview_current(self, preview):
        return self._workflow.preview_is_current(self.commands, preview["export_preview_id"], preview["export_hash"])

    def _matches_drawing_review(self, preview):
        return (self.source is not None and preview.get("result_id") == self.source["result_id"]
                and preview.get("result_hash") == self.source["result_hash"] and preview.get("filename") == self.filename.text()
                and preview.get("entity_ids") == self._checked() and self._workflow.matches_displayed_preview(preview))

    def poll(self):
        if self.preview is not None and not self._preview_current(self.preview):
            self.retire()
            self.error.setText("文件预检已过期、被替换或已使用；请重新预检。")
        self._update()

    def _preview(self):
        if not self._active() or not self.preview_button.isEnabled():
            return
        if not self.host.result_is_current() or not self._active() or self.source is None:
            return
        self.retire()
        stamp = self._generation
        source, name, ids = self.source, self.filename.text(), self._checked()
        self.phase = "preview"
        self.host._update()
        try:
            answer = self._command("preview")(**_args(source, "result_id", "result_hash"),
                filename=name, entity_ids=ids, format=FORMAT, workspace=self.host.window.workspace)
        except WorkbenchError as error:
            if self._active() and stamp == self._generation:
                self.error.setText(f"{error.code}：{error}（未写文件）")
        else:
            if (self._preview_current(answer) and self._active() and stamp == self._generation
                    and (not self.whole_drawing or self._matches_drawing_review(answer))):
                self.preview = answer
                self._show_plan()
            else:
                self._dismiss(answer)
                if self.whole_drawing and self._active() and stamp == self._generation:
                    self.error.setText("文件预检已失效或与本批定稿不符，未写文件。")
        finally:
            self.phase = None
            self.host._update()

    def _confirm(self):
        if (not self._active() or not self.confirm_button.isEnabled() or not self.host.result_is_current()
                or self.preview is None or self.running):
            return
        self.poll()
        if self.preview is None:
            return
        if self.whole_drawing and (not self._matches_drawing_review(self.preview)
                                   or self.plan_text.toPlainText() != self._plan_message(self.preview)):
            self.retire()
            self.error.setText("文件预检与当前显示不符，请重新预检。")
            return
        pending, self.preview = self.preview, None
        self._pending = pending
        stamp = self._generation
        self.phase = "confirm"
        self._show_plan()
        self.error.clear()
        self.host._update()
        try:
            answer = self._command("confirm")(
                **_args(pending, "result_id", "result_hash", "filename", "export_preview_id", "export_hash"),
                confirmed=True, workspace=self.host.window.workspace)
        except WorkbenchError as error:
            # Don't let a retired caller claim success, overwrite another ticket, or roll back the drawing.
            self._dismiss(pending)
            if self._active() and stamp == self._generation:
                self.error.setText(f"{error.code}：{error}（本次未发布，图纸编辑不撤回）")
        else:
            if self.host.owned():
                # Publication is not revoked when the UI hides in a post-install readback.
                self.result = answer
                self._readback_fault = None
                self._rechecked = False
                self._show_result()
        finally:
            self._pending = None
            self.phase = None
            self.host._update()

    def _read(self):
        if not self._active() or not self.read_button.isEnabled() or self.result is None or self.running:
            return
        original, stamp = self.result, self._generation
        self.phase = "read"
        self.error.clear()
        self.host._update()
        try:
            actual = self._command("read")(
                **_args(original, "result_id", "result_hash", "filename", "export_id", "file_sha256"),
                workspace=self.host.window.workspace)
        except WorkbenchError as error:
            if self._active() and stamp == self._generation and self.result is original:
                self._readback_fault = f"{error.code}：{error}"
                self._show_result()
        else:
            if self._active() and stamp == self._generation and self.result is original:
                self.result = actual
                self._rechecked = True
                self._readback_fault = None
                self._show_result()
        finally:
            self.phase = None
            self.host._update()
