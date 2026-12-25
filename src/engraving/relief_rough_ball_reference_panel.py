"""Desktop-only form around the common saved-v20 S24 comparison snapshot."""

import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import eng_reference_compare, relief_job, relief_rough_ball
from .document import WorkbenchError
from .eng_comparison_panel import EngComparisonReview, PairForm
from .relief_finishing_panel import _text

_PREFIX = "reliefRoughBallReference"
_PHASE_LABELS = ("平底粗相", "球头精相")


def _button(suffix, text):
    return QPushButton(text, objectName=_PREFIX+suffix, autoDefault=False, default=False)


def _require_report(snapshot, saved, workspace, path, spec, guard):
    invalid = WorkbenchError("PREVIEW_MISMATCH", "参考对照不属于当前已存两相、明确映射或所选参考，未显示任何动作。")
    if type(snapshot) is not eng_reference_compare.Snapshot:
        raise invalid
    try:
        report = snapshot.summary()
        expected = {
            "scope": eng_reference_compare.ROUGH_BALL_SCOPE, "units": "mm", "source_scope": relief_job.ROUGH_BALL_SAVED_SCOPE,
            "document_id": guard["document_id"], "revision": guard["expected_revision"],
            "operation_id": saved.operation_id, "source_plan_hash": saved.plan_hash,
            "preview_plan_hash": saved.preview.plan_hash, "phase_order": list(relief_rough_ball.PHASES),
            "row_count": len(snapshot.rows), "pair_count": 2,
            "can_write_eng": False, "writes_files": False, "machine_ready": False,
            "supports_export": False, "target_format_verified": False,
            "tool_change_verified": False, "stock_transition_verified": False, "inter_phase_connection": None,
        }
        if (any(report.get(k) != value for k, value in expected.items())
                or not eng_reference_compare.hash_value(report["comparison_hash"])
                or snapshot.reference_identity.root != workspace
                or snapshot.reference_identity.name.as_posix() != path
                or any(report[key] is not False for key in (
                    "can_write_eng", "writes_files", "machine_ready", "supports_export", "target_format_verified",
                    "tool_change_verified", "stock_transition_verified"))):
            raise invalid
        for i, (phase, pair, declared, operand) in enumerate(zip(
                report["phases"], report["pairs"], spec["pairs"], saved.preview.operands, strict=True)):
            setup = operand.source.parameters
            if (any(pair.get(k) != value for k, value in declared.items())
                    or pair["phase_index"] != i or pair["source_hash"] != operand.phase_hash
                    or phase["phase"] != declared["phase"] or phase["phase_index"] != i
                    or phase["phase_hash"] != operand.phase_hash or phase["source_s19_plan_hash"] != operand.source.plan_hash
                    or phase["grid_id"] != operand.source.grid_id or phase["boundary_id"] != operand.source.boundary_id
                    or phase["frame"] != setup["frame"] or phase["tool"] != setup["tool"]
                    or phase["step_count"] != operand.count):
                raise invalid
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise invalid from error


def _check_page(snapshot, page, offset, limit):
    # Compare the displayed page to the exact immutable serialization from S24.
    # The core already checked every source action and selected block.
    stop = offset + limit
    if page != (json.loads(snapshot.metadata) | {
            "offset": offset, "next_offset": stop if stop < len(snapshot.rows) else None,
            "rows": [json.loads(line) for line in snapshot.rows[offset:stop]],
    }):
        raise WorkbenchError("PREVIEW_MISMATCH", "分页不属于同一冻结参考对照，已清空两相。")


class RoughBallReferencePanel(QWidget):
    def __init__(self, window, dialog, guard, active, back):
        super().__init__(objectName=_PREFIX+"View")
        self.window, self.dialog, self.guard = window, dialog, guard
        self.current = active
        self.saved = None
        self.epoch = 0
        self.busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scope = _text(_PREFIX+"Scope",
            "ENG 参考对照（只读） · 毫米。仅比较明确区间的切段起末 XYZ；"
            "不验证刀型、换刀、粗后毛坯、目标格式或实机，不写出。")
        layout.addWidget(self.scope)
        self.views = QStackedWidget(objectName=_PREFIX+"Views")
        layout.addWidget(self.views, 1)
        options = QWidget()
        fields = QFormLayout(options)
        path_row = QHBoxLayout()
        self.path = QLineEdit(objectName=_PREFIX+"Path",
                              placeholderText="工作区内的字面相对路径（用 / 分隔）")
        self.path.setAccessibleName("ENG 参考相对路径")
        self.choose = _button("Pick", "选择工作区参考…")
        path_row.addWidget(self.path, 1)
        path_row.addWidget(self.choose)
        fields.addRow("已有 ENG 参考", path_row)
        self.mappings = QTabWidget(objectName=_PREFIX+"Mappings")
        fields.addRow(self.mappings)
        self.run = _button("Compare", "计算两相只读对照")
        fields.addRow(self.run)
        self.input = QScrollArea(objectName=_PREFIX+"Input")
        self.input.setWidgetResizable(True)
        self.input.setWidget(options)
        self.views.addWidget(self.input)
        self.review = EngComparisonReview(self._reading, self._failed, check_page=_check_page, compact=True)
        self.views.addWidget(self.review)

        self.error = _text(_PREFIX+"Error")
        layout.addWidget(self.error)
        nav = QHBoxLayout()
        self.back = _button("Back", "返回已存两相动作")
        self.edit = _button("Edit", "返回明确映射")
        nav.addWidget(self.back)
        nav.addStretch(1)
        nav.addWidget(self.edit)
        layout.addLayout(nav)

        self.back.clicked.connect(back)
        self.edit.clicked.connect(self._changed)
        self.path.textChanged.connect(self._changed)
        self.choose.clicked.connect(self._pick)
        self.run.clicked.connect(self._run)
        self.mappings.currentChanged.connect(self._changed)
        self._sync()

    def controls(self):
        return (self, self.views, self.scope, self.input, self.path, self.choose, self.run, self.mappings, self.error,
                self.back, self.edit, *self.review.controls())

    def _active(self):
        return self.saved is not None and self.current(self.saved)

    def _reading(self):
        return self._active() and self.views.currentWidget() is self.review

    def _sync(self):
        if not isValid(self):
            return
        active = self._active()
        picking = active and self.views.currentWidget() is self.input
        self.path.setEnabled(picking)
        self.choose.setEnabled(picking and not self.busy)
        self.edit.setVisible(active and not picking)
        self.run.setEnabled(picking and not self.busy and bool(self.path.text()) and self.mappings.count() == 2
                            and all(self.mappings.widget(i).ready() for i in range(2)))

    def _changed(self, *_):
        self.epoch += 1
        self.review.clear()
        self.views.setCurrentWidget(self.input)
        self.error.clear()
        self._sync()

    def _failed(self, issue):
        self._changed()
        self.error.setText(f"未显示任何对照行 [{issue.code}]：{issue}")

    def retire(self):
        self.saved = None
        with QSignalBlocker(self.path), QSignalBlocker(self.mappings):
            self.path.clear()
            while self.mappings.count():
                page = self.mappings.widget(0)
                self.mappings.removeTab(0)
                page.hide()
                page.setParent(None)
                page.deleteLater()
        self._changed()

    def bind(self, saved):
        self.retire()
        self.saved = saved
        with QSignalBlocker(self.mappings):
            for phase, label, operand in zip(relief_rough_ball.PHASES, _PHASE_LABELS, saved.preview.operands, strict=True):
                settings = operand.source.parameters
                lane = {"phase": phase, "operation_id": saved.operation_id, "frame": settings["frame"],
                        "tool": settings["tool"], "step_count": operand.count}
                form = PairForm((), None, self._changed, lane=lane, rough_ball=True)
                form.setObjectName(_PREFIX+phase.title()+"Mapping")
                self.mappings.addTab(form, label)
        self._sync()

    def _pick(self):
        if not self._active() or self.busy:
            return
        stamp = self.epoch
        selected, _ = QFileDialog.getOpenFileName(self.dialog, "选择已有工作区 ENG 参考", str(self.window.workspace),
                                                   "ENG (*.eng *.ENG)")
        if not isValid(self) or not selected or self.epoch != stamp or not self._active():
            return
        try:
            path = Path(selected).relative_to(self.window.workspace).as_posix()
        except ValueError:
            self.path.clear()
            self._failed(WorkbenchError("PATH_OUTSIDE_WORKSPACE", "所选参考不在当前工作区内。"))
            return
        self.path.setText(path)

    def _run(self):
        if not self._active() or self.busy or not self.run.isEnabled():
            return
        self._changed()
        stamp, saved, path = self.epoch, self.saved, self.path.text()

        def still():
            return isValid(self) and self.epoch == stamp and self.saved is saved and self._active()

        self.busy = True
        self._sync()
        try:
            spec = {"units": "mm", "pairs": [self.mappings.widget(i).spec() for i in range(2)]}
            snapshot = self.window.commands._rough_ball_relief_eng_comparison(
                path, spec, saved.operation_id, saved.plan_hash, saved.preview.plan_hash, **self.guard,
                workspace=self.window.workspace, reviewed=saved,
            )
            if not still():
                return
            _require_report(snapshot, saved, self.window.workspace, path, spec, self.guard)
            if not still():
                return
            self.views.setCurrentWidget(self.review)
            if still():
                self.review.show_snapshot(snapshot)
        except WorkbenchError as issue:
            if still():
                self._failed(issue)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
            if still():
                self._failed(WorkbenchError("INVALID_ENG_COMPARE_SPEC", "请输入明确的整数区间和有限毫米数值；不推定缺省值。"))
        finally:
            self.busy = False
            self._sync()
