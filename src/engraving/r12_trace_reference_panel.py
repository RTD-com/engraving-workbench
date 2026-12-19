"""Desktop-only, explicitly mapped S24 review of one current named R12 plan."""

import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QPushButton, QScrollArea,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import eng_reference_compare as compare
from .document import WorkbenchError
from .eng_comparison_panel import EngComparisonReview, PairForm
from .relief_finishing_panel import _strict_mm, _text

_PREFIX = "r12TraceReference"
_FALSE_FLAGS = ("whole_file_integrity_verified", "motion_classification_verified", "tool_change_verified",
                "target_event_semantics_verified", "physical_verified", "target_format_verified",
                "active_cam_operation", "executable_model", "can_write_eng", "writes_files",
                "machine_ready", "supports_export")


def _button(name, label):
    return QPushButton(label, objectName=_PREFIX + name, autoDefault=False, default=False)


def _require_report(snapshot, plan, workspace, path, spec):
    invalid = WorkbenchError("PREVIEW_MISMATCH", "对照与当前原序复算、参考文件或明确映射不符，未显示动作。")
    if type(snapshot) is not compare.Snapshot:
        raise invalid
    try:
        report = snapshot.summary()
        expected = {key: plan[key] for key in ("document_id", "revision", "operation_id", "step_count", "frame", "r12_source")}
        expected.update(scope=compare.R12_TRACE_SCOPE, schema_version=compare.VERSION, units="mm",
                        source_review_scope=plan["scope"], source_review_hash=plan["review_hash"],
                        source_model_hash=plan["s17_model_hash"], source_record_id=plan["plan_id"],
                        source_record_name=plan["name"], source_record_hash=plan["record_hash"],
                        position_tolerance_mm=spec["position_tolerance_mm"],
                        angle_tolerance_deg=spec["angle_tolerance_deg"], pair_count=len(spec["pairs"]),
                        row_count=len(snapshot.rows), interblock_motion="not_inferred",
                        scope_of_match="selected_plan_cut_position_and_true_xy_arc_evidence_only")
        if (any(report[key] != value for key, value in expected.items())
                or any(report[key] is not False for key in _FALSE_FLAGS)
                or not compare.hash_value(report["comparison_hash"]) or not compare.hash_value(report["reference_sha256"])
                or snapshot.reference_identity.root != workspace or snapshot.reference_identity.name.as_posix() != path):
            raise invalid
        start = 0
        for i, (pair, declared) in enumerate(zip(report["pairs"], spec["pairs"], strict=True)):
            n = max(declared["action_count"], declared["record_count"])
            if (any(pair[key] != value for key, value in declared.items())
                    or pair["operation_kind"] != compare.R12_TRACE_KIND or pair["source_hash"] != plan["s17_model_hash"]
                    or pair["frame"] != plan["frame"]
                    or (pair["pair_index"], pair["first_row_index"], pair["row_count"]) != (i, start, n)):
                raise invalid
            start += n
        if start != len(snapshot.rows):
            raise invalid
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise invalid from error


def _require_page(snapshot, page, offset, limit):
    # Confirm the displayed page is from this frozen S24 comparison.
    stop = offset + limit
    metadata = json.loads(snapshot.metadata)
    if page != (metadata | {"offset": offset, "next_offset": stop if stop < len(snapshot.rows) else None,
                           "rows": [json.loads(line) for line in snapshot.rows[offset:stop]]}):
        raise WorkbenchError("PREVIEW_MISMATCH", "分页不属于同一原序沿线参考对照。")
    members = metadata["r12_source"]["members"]
    for row in page["rows"]:
        step = row["plan"]
        if step is not None and step["motion"] == "cut":
            layer, path = step["path_ref"]
            if (type(layer) is int and layer >= 0 and type(path) is int and 0 <= path < len(members)
                    and row.get("plan_r12_witness") == members[path] | {"layer_index": layer, "path_index": path}
                    and step["entity_id"] == members[path]["entity_id"]):
                continue
        elif "plan_r12_witness" not in row and row["status"] not in ("match", "difference"):
            continue
        raise WorkbenchError("PREVIEW_MISMATCH", "行的原序见证不属于实际切段，未显示对照。")


class R12TraceReferencePanel(QWidget):
    def __init__(self, context, active, parent):
        super().__init__(parent, objectName=_PREFIX + "Panel")
        self._context, self._active = context, active
        self._page = None
        self._epoch = 0
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.source = _text(_PREFIX + "Source")
        layout.addWidget(self.source)
        layout.addWidget(_text(_PREFIX + "Scope", "仅比明确区间的实际切段位置和有向真弧；"
                               "进退、虚拟空移不可比，不推定换刀、块间动作或实机，不写出。"))
        self.views = QStackedWidget(objectName=_PREFIX + "Views")
        layout.addWidget(self.views, 1)
        fields = QWidget()
        form = QFormLayout(fields)
        self.path = QLineEdit(objectName=_PREFIX + "Path", placeholderText="工作区内已有文件的相对路径（用 / 分隔）")
        self.path.setAccessibleName("ENG 参考相对路径")
        self.pick = _button("Pick", "选择工作区参考…")
        path_line = QHBoxLayout()
        path_line.addWidget(self.path, 1)
        path_line.addWidget(self.pick)
        form.addRow("已有 ENG 参考", path_line)
        self.units = QCheckBox("本次参考坐标按毫米解释", objectName=_PREFIX + "Mm")
        form.addRow(self.units)
        self.position = QLineEdit(objectName=_PREFIX + "PositionTolerance")
        self.angle = QLineEdit(objectName=_PREFIX + "AngleTolerance")
        for field, label in ((self.position, "位置容差 (mm)"), (self.angle, "角度容差 (°)")):
            field.setAccessibleName(label)
            form.addRow(label, field)
        self.mappings = QTabWidget(objectName=_PREFIX + "Mappings")
        self.mappings.setMovable(True)
        form.addRow(self.mappings)
        self.add = _button("AddMapping", "添加映射")
        self.remove = _button("RemoveMapping", "删除当前映射")
        changes = QHBoxLayout()
        changes.addWidget(self.add)
        changes.addWidget(self.remove)
        form.addRow(changes)
        self.run = _button("Compare", "计算原序沿线只读对照")
        form.addRow(self.run)
        self.input = QScrollArea(objectName=_PREFIX + "Input")
        self.input.setWidgetResizable(True)
        self.input.setWidget(fields)
        self.views.addWidget(self.input)
        self.review = EngComparisonReview(self._reading, self._failed, check_page=_require_page, compact=True)
        self.views.addWidget(self.review)
        self.error = _text(_PREFIX + "Error")
        layout.addWidget(self.error)
        self.edit = _button("Edit", "返回明确映射")
        layout.addWidget(self.edit)

        for field in (self.path, self.position, self.angle):
            field.textChanged.connect(self._changed)
        self.units.toggled.connect(self._changed)
        self.pick.clicked.connect(self._pick)
        self.run.clicked.connect(self._run)
        self.edit.clicked.connect(self._changed)
        self.add.clicked.connect(self._add)
        self.remove.clicked.connect(self._remove)
        self.mappings.tabBar().tabMoved.connect(self._reindex)
        self.sync()

    def _current(self):
        return (isValid(self) and self._page is not None and self.isVisible()
                and self._context.active() and self._active(self._page))

    def _reading(self):
        return self._current() and self.views.currentWidget() is self.review

    def _editing(self):
        return self._current() and self.views.currentWidget() is self.input and not self._busy

    def sync(self):
        if not isValid(self):
            return
        ready = self._editing()
        count = self.mappings.count()
        self.input.setEnabled(ready)
        self.edit.setVisible(self._reading())
        self.add.setEnabled(ready and count < compare.MAX_PAIRS)
        self.remove.setEnabled(ready and count > 1)
        self.run.setEnabled(ready and self.units.isChecked() and bool(count)
                            and all(field.text().strip() for field in (self.path, self.position, self.angle))
                            and all(self.mappings.widget(i).ready() for i in range(count)))

    def bind(self, page):
        if not isValid(self) or self._page is page:
            return
        self._page = page
        if page is None:
            self.source.setText("先按当前原件复算具名声明。")
            self.source.setToolTip("")
        else:
            frame = page["frame"]
            self.source.setText(f"已复算「{page['name']}」 · 工件系 {frame['frame_id']} · "
                                f"图纸原点 {frame['origin_drawing_xy_mm']} mm")
            self.source.setToolTip(page["review_hash"])
        self.clear_view()

    def _append(self):
        page = self._page
        lane = {key: page[key] for key in ("operation_id", "frame", "step_count")}
        form = PairForm((), None, self._changed, lane=lane, r12_trace=True)
        i = self.mappings.count()
        self.mappings.addTab(form, f"映射 {i}")
        self.mappings.setCurrentIndex(i)

    def _drop(self, index):
        old = self.mappings.widget(index)
        self.mappings.removeTab(index)
        old.hide()
        old.setParent(None)
        old.deleteLater()

    def clear_view(self, *_):
        if not isValid(self):
            return
        with (QSignalBlocker(self.mappings), QSignalBlocker(self.path), QSignalBlocker(self.position),
              QSignalBlocker(self.angle), QSignalBlocker(self.units)):
            for field in (self.path, self.position, self.angle):
                field.clear()
            self.units.setChecked(False)
            while self.mappings.count():
                self._drop(0)
            if self._page is not None:
                self._append()
        self._changed()

    def _reindex(self, *_):
        for i in range(self.mappings.count()):
            self.mappings.setTabText(i, f"映射 {i}")
        self._changed()

    def _add(self):
        if self._editing() and self.mappings.count() < compare.MAX_PAIRS:
            self._append()
            self._reindex()

    def _remove(self):
        if self._editing() and self.mappings.count() > 1:
            self._drop(self.mappings.currentIndex())
            self._reindex()

    def _changed(self, *_):
        self._epoch += 1
        if isValid(self):
            self.review.clear()
            self.views.setCurrentWidget(self.input)
            self.error.clear()
            self.sync()

    def _failed(self, issue):
        self._changed()
        if isValid(self) and self._current():
            self.error.setText(f"未显示参考对照 [{issue.code}]：{issue}")

    def _pick(self):
        if not self._editing():
            return
        stamp = self._epoch
        workspace = self._context.window.workspace
        selected, _ = QFileDialog.getOpenFileName(self._context.dialog, "选择已有工作区 ENG 参考",
                                                   str(workspace), "ENG (*.eng *.ENG)")
        if not selected or not self._editing() or self._epoch != stamp:
            return
        try:
            self.path.setText(Path(selected).relative_to(workspace).as_posix())
        except ValueError:
            self.path.clear()
            self._failed(WorkbenchError("PATH_OUTSIDE_WORKSPACE", "所选参考不在当前工作区内。"))

    def _run(self):
        if not self._editing() or not self.run.isEnabled():
            return
        page, stamp = self._page, self._epoch + 1
        self._busy = True

        def still():
            return self._current() and self._epoch == stamp and self._page is page

        try:
            self._changed()
            if not still():
                return
            path = self.path.text()
            workspace = self._context.window.workspace
            spec = {"units": "mm", "position_tolerance_mm": _strict_mm(self.position.text().strip(), "位置容差"),
                    "angle_tolerance_deg": _strict_mm(self.angle.text().strip(), "角度容差"),
                    "pairs": [self.mappings.widget(i).spec() for i in range(self.mappings.count())]}
            args = {key: page[key] for key in ("plan_id", "name", "record_hash", "review_hash")}
            snapshot = self._context.commands._project_r12_trace_eng_comparison_snapshot(
                path, spec, **args, **self._context.guard, workspace=workspace, view_current=still,
            )
            if still():
                _require_report(snapshot, page, workspace, path, spec)
            if still():
                self.views.setCurrentWidget(self.review)
                if still():
                    self.review.show_snapshot(snapshot)
        except WorkbenchError as issue:
            if still():
                self._failed(issue)
        except (TypeError, ValueError, OverflowError):
            if still():
                self._failed(WorkbenchError("INVALID_ENG_COMPARE_SPEC", "请输入明确的整数区间和有限的平移、容差数值。"))
        finally:
            self._busy = False
            self.sync()
