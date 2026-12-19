"""Synthetic, offscreen v21 rectangle declaration removal; no system/device acceptance."""

from copy import deepcopy
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtWidgets import QComboBox, QFileDialog, QLabel, QMenu, QPushButton

from engraving import rectangle_contour_plan as plan, rectangle_contour_toolpath, storage
from engraving.document import WorkbenchError
from engraving.rectangle_contour_remove_panel import MENU_TITLE
import test_cam
import test_s17_split_convex_line_toolpath as convex
import test_s22_rectangle_points_desktop as points


class RemoveRectangleDesktopTests(TestCase):
    ui = points.RectanglePointsDesktopTests
    support = ui.support
    setUpClass = classmethod(ui.setUpClass.__func__)
    setUp, dispose, project = ui.setUp, ui.dispose, ui.project
    tool, state, draw, identify, request, approve, save = (
        ui.tool, ui.state, ui.draw, ui.identify, ui.request, ui.approve, ui.save)

    def action(self, menu, title):
        group, = [m for m in self.win.menuBar().findChildren(QMenu) if m.title() == menu]
        a, = [a for a in group.actions() if a.text() == title]
        return a

    def open(self):
        self.action("加工", MENU_TITLE).trigger()
        d = self.win._operation_form
        self.assertEqual(d.objectName(), "rectangleContourRemoveDialog")
        self.plan = d.findChild(QComboBox, "rectangleContourRemovePlan")
        self.detail, self.msg = (d.findChild(QLabel, "rectangleContourRemove" + s) for s in ("Detail", "Status"))
        self.prepare, self.confirm, self.cancel, self.reload = (
            d.findChild(QPushButton, "rectangleContourRemove" + s) for s in ("Prepare", "Confirm", "Cancel", "Reload"))
        return d

    def choose(self, rec):
        self.assertIsNone(self.plan.currentData())
        self.assertFalse(self.prepare.isEnabled())
        self.assertFalse(self.confirm.isEnabled())
        self.assertFalse(self.confirm.autoDefault())
        self.plan.setCurrentIndex(self.plan.findData(rec["id"]))
        self.assertTrue(self.prepare.isEnabled(), self.msg.text())
        for key in ("name", "id", "record_hash"):
            self.assertIn(rec[key], self.detail.text())

    def test_same_name_other_recipe_and_live_operation_untouched_one_undo_then_explicit_save_open(self):
        rec, _ = self.project()
        c, doc = self.c, self.c.document
        # Two *different* real declaration types have the same label. Only the v21 slot is selected.
        helper = convex.SplitConvexLineToolpathTests
        edges = helper.native(self, ((0., 0.), (20., 0.), (7., 17.)))
        args = helper.request(self, edges)
        preview = c.preview_convex_line_contour_toolpath(**args, limit=1)
        other = c.confirm_project_convex_line_contour_plan(**args, name=rec["name"],
                                                            model_hash=preview["model_hash"], confirmed=True)["plan"]
        self.assertNotEqual(other["id"], rec["id"])
        box, holes = test_cam.plate(c)
        spec = dict(entity_ids=[box, *holes], spec=test_cam.SPEC, **c.guard())
        cam_id = c.cam_commit(**spec, request_id="another operation",
                              plan_hash=c.cam_preview(**spec)["plan_hash"])["operation_id"]
        c.select_entities([box])
        self.action("文件", "保存").trigger()
        original_file = self.path.read_bytes()
        doc_before, i, selection = doc.drawing, doc._index, doc.selection
        with (patch.object(storage, "save_project", side_effect=AssertionError("automatic save")),
              patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("unexpected preview"))):
            self.open()
            self.choose(rec)
            self.assertIn("当前匹配", self.detail.text())
            self.prepare.click()
            self.assertIs(doc_before, doc.drawing)
            self.assertTrue(self.confirm.isEnabled())
            self.confirm.click()
            self.confirm.clicked.emit()
            self.assertIn("已在工程内存", self.msg.text())
        self.assertEqual(doc.drawing, replace(doc_before, rectangle_contour_plan=None))
        self.assertEqual(doc._index, i + 1)
        self.assertEqual(doc.selection, selection)
        self.assertEqual(original_file, self.path.read_bytes())
        self.win.undo_action.trigger()
        self.assertIs(doc.drawing, doc_before)
        self.assertNotIn("已在工程内存", self.msg.text())
        self.win.redo_action.trigger()
        self.assertIsNone(doc.drawing.rectangle_contour_plan)
        self.assertEqual(original_file, self.path.read_bytes())
        self.action("文件", "保存").trigger()
        after = json.loads(self.path.read_bytes())
        self.assertNotIn("rectangle_contour_plan", after)
        self.assertEqual(after["convex_line_contour_plan"], other)
        self.assertEqual(after["cam_operations"], json.loads(original_file)["cam_operations"])
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            self.action("文件", "打开工程").trigger()
        self.assertIsNot(c.document, doc)
        self.assertEqual(c.document.drawing, doc.drawing)
        self.assertEqual(c.document.drawing.cam_operations[0].id, cam_id)
        self.open()
        self.assertIn("未保存", self.msg.text())
        self.assertFalse(self.prepare.isEnabled())

    def test_stale_source_shown_with_reason_removed_without_computing_and_old_review_never_reused(self):
        rec, _ = self.project()
        c = self.c
        old = c.read_project_rectangle_contour_plan(**self.identify(rec), limit=1)
        edge = rec["recipe"]["edges"][1]["entity_id"]
        c.move_entities([edge], (.25, 0.), **c.guard())
        stale = c.document.drawing
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("stale recalculated")):
            self.open()
            self.choose(rec)
            self.assertIn("已失效", self.detail.text())
            self.assertIn(edge, self.detail.text())
            self.assertIn("RECTANGLE_PLAN_SOURCE_CHANGED", self.detail.text())
            self.prepare.click()
            self.confirm.click()
        self.assertEqual(c.document.drawing, replace(stale, rectangle_contour_plan=None))
        with self.assertRaises(WorkbenchError) as error:
            c.inspect_project_rectangle_contour_plan_points(**self.identify(rec), review_hash=old["review_hash"],
                                                           points_work_xy_mm=[[0., 0.]])
        self.assertEqual(error.exception.code, "PROJECT_RECTANGLE_PLAN_MISMATCH")
        self.ui.open(self)
        self.assertIn("未保存", self.status.text())
        self.assertFalse(self.inspect.isEnabled())
        self.win.undo_action.trigger()
        self.assertIs(c.document.drawing, stale)
        self.ui.open(self)
        self.assertIn("失效", self.status.text())
        self.assertFalse(self.inspect.isEnabled())

    def test_s22_remains_read_only_and_previous_report_or_confirm_never_revives(self):
        rec, _ = self.project()
        c = self.c
        old_page = c.read_project_rectangle_contour_plan(**self.identify(rec), limit=1)
        review = self.ui.open(self)
        self.ui.bind(self, rec)
        self.input.setPlainText("0,0")
        self.inspect.click()
        self.frame.setCurrentIndex(1)
        self.assertEqual(self.table.rowCount(), 1)
        self.assertFalse(any("移除" in b.text() for b in review.findChildren(QPushButton)))
        self.open()
        self.assertEqual(self.table.rowCount(), 0)
        self.choose(rec)
        self.prepare.click()
        self.confirm.click()
        self.win.undo_action.trigger()
        self.assertIsNotNone(c.document.drawing.rectangle_contour_plan)
        with self.assertRaises(WorkbenchError) as err:
            c.inspect_project_rectangle_contour_plan_points(**self.identify(rec), review_hash=old_page["review_hash"],
                                                           points_work_xy_mm=[[0., 0.]])
        self.assertEqual(err.exception.code, "PREVIEW_MISMATCH")
        self.confirm.clicked.emit()
        self.assertIsNotNone(c.document.drawing.rectangle_contour_plan)

    def test_cancel_combo_aba_hide_and_reopen_identical_file_never_confirm_an_old_choice(self):
        rec, _ = self.project()
        original = self.c.document.drawing
        d = self.open()
        for mode in ("cancel", "row", "hide"):
            if self.plan.currentIndex() != 0:
                self.plan.setCurrentIndex(0)
            self.choose(rec)
            self.prepare.click()
            if mode == "cancel":
                self.cancel.click()
            elif mode == "row":
                self.plan.setCurrentIndex(0)
                self.plan.setCurrentIndex(1)
            else:
                d.hide()
                d.show()
                self.reload.click()
            self.confirm.clicked.emit()
            self.assertIs(self.c.document.drawing, original)
        self.choose(rec)
        self.prepare.click()
        self.c.open_project(self.path, **self.c.guard())
        self.confirm.clicked.emit()
        self.assertEqual(self.c.document.drawing, original)
        self.assertIsNone(self.plan.currentData())

    def test_same_name_recreated_with_new_identity_never_consumes_old_confirmation(self):
        rec, _ = self.project()
        c = self.c
        self.open()
        self.choose(rec)
        self.prepare.click()
        c.remove_project_rectangle_contour_plan(**self.identify(rec), confirmed=True)
        params = rec["recipe"] | c.guard()
        trial = c.preview_rectangle_contour_toolpath(**params, limit=1)
        replacement = c.confirm_project_rectangle_contour_plan(**params, name=rec["name"],
                                                               model_hash=trial["model_hash"], confirmed=True)["plan"]
        self.assertNotEqual(replacement["id"], rec["id"])
        self.assertNotEqual(replacement["record_hash"], rec["record_hash"])
        self.confirm.clicked.emit()
        with self.assertRaises(WorkbenchError) as err:
            c.remove_project_rectangle_contour_plan(**self.identify(rec), confirmed=True)
        self.assertEqual(err.exception.code, "PROJECT_RECTANGLE_PLAN_MISMATCH")
        self.assertEqual(c.inspect_project_rectangle_contour_plan(**c.guard())["plan"], replacement)
        self.open()
        self.choose(replacement)

    def test_tampered_metadata_cannot_be_selected_even_with_the_same_visible_name(self):
        rec, _ = self.project()
        c = self.c
        describe = c.inspect_project_rectangle_contour_plan
        for field in ("id", "record_hash", "status", "source_issues", "writes_files"):
            def wrong(**args):
                report = deepcopy(describe(**args))
                if field in ("id", "record_hash"):
                    report["plan"][field] = "0" * len(rec[field])
                else:
                    report[field] = {"status": "stale", "source_issues": [{"code": "x"}], "writes_files": True}[field]
                return report
            with self.subTest(field=field), patch.object(c, "inspect_project_rectangle_contour_plan", side_effect=wrong):
                self.open()
                self.assertIn("PREVIEW_MISMATCH", self.msg.text())
                self.assertEqual(self.plan.count(), 1)
                self.prepare.clicked.emit()
                self.confirm.clicked.emit()
                self.assertEqual(describe(**c.guard())["plan"], rec)

    def test_row_or_native_selection_aba_between_identity_check_and_edit_cannot_remove(self):
        rec, _ = self.project()
        c, exact = self.c, plan._exact_plan
        for how in ("row", "selection"):
            self.open()
            self.choose(rec)
            self.prepare.click()
            def interrupted(*args):
                result = exact(*args)
                if how == "row":
                    self.plan.setCurrentIndex(0)
                    self.plan.setCurrentIndex(1)
                else:
                    c.select_entities([rec["recipe"]["edges"][0]["entity_id"]])
                    c.select_entities([])
                return result
            before = c.document.drawing
            with (patch.object(plan, "_exact_plan", side_effect=interrupted),
                  patch.object(c.document, "edit", side_effect=AssertionError("late edit"))):
                self.confirm.click()
            self.assertIs(c.document.drawing, before)
            self.assertNotIn("已在工程内存", self.msg.text())

    def test_failed_postcommit_readback_says_unverified_and_does_not_retry(self):
        rec, _ = self.project()
        self.open()
        self.choose(rec)
        self.prepare.click()
        before = self.c.document._index
        with patch.object(self.c, "inspect_project_rectangle_contour_plan", side_effect=WorkbenchError("READ_ERROR", "不可读")):
            self.confirm.click()
            self.confirm.clicked.emit()
        self.assertEqual(self.c.document._index, before + 1)
        self.assertIsNone(self.c.document.drawing.rectangle_contour_plan)
        self.assertNotIn("已在工程内存", self.msg.text())
        self.assertIn("未核实", self.msg.text())
        self.assertIn("READ_ERROR", self.msg.text())

    def test_late_postcommit_readback_cannot_report_removal_after_undo(self):
        rec, _ = self.project()
        c = self.c
        self.open()
        self.choose(rec)
        self.prepare.click()
        inspect = c.inspect_project_rectangle_contour_plan
        def undo_in_readback(**args):
            outcome = inspect(**args)
            c.undo(**c.guard())
            return outcome
        with patch.object(c, "inspect_project_rectangle_contour_plan", side_effect=undo_in_readback):
            self.confirm.click()
        self.assertEqual(inspect(**c.guard())["plan"], rec)
        self.assertNotIn("已在工程内存", self.msg.text())
