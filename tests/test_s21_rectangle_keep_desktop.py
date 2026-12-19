"""Synthetic S30 -> separate in-memory v21 confirmation -> reopened S22 desktop probes."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from engraving import rectangle_contour_plan, storage
from engraving.document import WorkbenchError
import test_s22_rectangle_points_desktop as points
import test_s30_chinese_drawing_profile_desktop as drawing


class KeepRectangleDesktopTests(unittest.TestCase):
    helpers = drawing.DrawingProfileDesktopTests
    setUpClass = classmethod(helpers.setUpClass.__func__)
    setUp, dispose, action, state, open = helpers.setUp, helpers.dispose, helpers.action, helpers.state, helpers.open
    draw, configure, stage = helpers.draw, helpers.configure, helpers.stage

    def preview(self, origin=(0., 0.), mirror=False):
        d, ui, p, ids = self.draw(origin, mirror=mirror)
        self.configure(p, ids, origin, mirror=mirror)
        self.assertFalse(p.keep_button.isEnabled())
        self.stage(p)
        self.assertFalse(p.keep_button.isEnabled())
        p.compute_button.click()
        self.assertIsNotNone(p.page, p.status.text())
        self.assertFalse(p.keep_button.isEnabled())
        return d, ui, p, ids

    def keep(self, p, name="木牌外框"):
        p.plan_name.setText(name)
        self.assertTrue(p.keep_button.isEnabled())
        self.assertFalse(p.keep_button.autoDefault())
        p.keep_button.click()
        return self.c.inspect_project_rectangle_contour_plan(**self.c.guard())["plan"]

    def test_distinct_named_action_uses_exact_s17_model_and_one_undoable_edit(self):
        _, ui, p, ids = self.preview()
        p.next_button.click()
        page = deepcopy(p.page)
        r = deepcopy(p.review)
        c, doc = self.c, self.c.document
        before, index, files = doc.drawing, doc._index, self.state()[-1]
        with (patch.object(c, "_confirm_project_rectangle_contour_plan", wraps=c._confirm_project_rectangle_contour_plan) as write,
              patch.object(storage, "save_project", side_effect=AssertionError("implicit save"))):
            record = self.keep(p)
            p.keep_button.clicked.emit()
            write.assert_called_once()
        self.assertIsNotNone(record, p.status.text())
        self.assertIn("本次操作未写盘", p.status.text())
        self.assertIn(record["id"], p.status.text())
        self.assertEqual(write.call_args.kwargs["model_hash"], page["s17_model_hash"])
        self.assertNotEqual(page["s17_model_hash"], page["model_hash"])
        self.assertEqual(record["recipe"], {"edges": r["source_edges"], "spec": r["parameters"],
                                             "setup": r["machining_setup"], "intent": r["intent"]})
        self.assertEqual(set(record["source_geometry"]), {ids[i] for i in (2, 5, 1, 4)})
        self.assertIsNone(ui.result)
        self.assertIsNone(p.page)
        self.assertFalse(self.window.canvas._preview)
        self.assertEqual(replace(doc.drawing, rectangle_contour_plan=None), before)
        self.assertEqual(doc._index, index+1)
        self.assertEqual(self.state()[-1], files)
        self.window.undo_action.trigger()
        self.assertEqual(doc.drawing, before)
        self.assertNotIn("已在工程内存", p.status.text())
        self.window.redo_action.trigger()
        self.assertEqual(doc.drawing.rectangle_contour_plan.id, record["id"])
        self.assertIsNone(ui.result)

    def test_ordinary_save_reopen_then_read_real_s22_menu_on_far_mirrored_plan(self):
        origin = (-735641.125, 623721.375)
        d, ui, p, _ = self.preview(origin, mirror=True)
        record = self.keep(p, "镜像四边甲")
        self.assertIsNotNone(record, p.status.text())
        d.close()
        path = self.workspace / "合成四边.cad.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.action("保存").trigger()
        data = json.loads(path.read_bytes())
        self.assertEqual(data["schema_version"], 21)
        self.assertEqual(data["rectangle_contour_plan"], record)
        self.assertFalse({"steps", "model_hash", "program", "device"} & record.keys())
        old = self.c.document
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        self.assertIsNot(old, self.c.document)
        self.assertFalse(self.c.document.drawing.cam_operations)
        self.win = self.window
        points.RectanglePointsDesktopTests.open(self)
        points.RectanglePointsDesktopTests.bind(self, record)
        self.assertIn(str(origin), self.origin.text())
        ctx = {"plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"], **self.c.guard()}
        reviewed = self.c.read_project_rectangle_contour_plan(**ctx, limit=100)
        expected = self.c.inspect_project_rectangle_contour_plan_points(
            **ctx, review_hash=reviewed["review_hash"], points_work_xy_mm=[[4., 4.], [-15., 3.]])
        prior = self.state()
        self.input.setPlainText("4, 4\n-15, 3")
        self.inspect.click()
        self.assertTrue(self.frame.isEnabled(), self.status.text())
        for result in expected["frames"]:
            self.frame.setCurrentIndex(self.frame.findData(result["frame_index"]))
            self.assertEqual([self.table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(2)], result["samples"])
        self.assertEqual(self.state(), prior)

    def test_cancel_bad_name_and_tampered_page_do_not_commit(self):
        _, _, p, _ = self.preview()
        before = self.state()
        for invalid in (" ", "a/b", "序" * 81):
            self.assertIsNone(self.keep(p, invalid))
            self.assertIn("INVALID_ARGUMENT", p.status.text())
        p.plan_name.setText("待取消")
        p.cancel_button.click()
        p.keep_button.clicked.emit()
        self.assertEqual(self.state(), before)
        for target in ("page", "readable"):
            self.stage(p)
            p.compute_button.click()
            if target == "page":
                p.page["s17_model_hash"] = p.page["model_hash"]
            else:
                p.steps_text.appendPlainText("另一套试算")
            with patch.object(self.c, "_confirm_project_rectangle_contour_plan", side_effect=AssertionError("wrong review")):
                self.assertIsNone(self.keep(p))
            self.assertEqual(self.state(), before)

    def test_existing_declaration_is_never_replaced_even_if_its_sources_disappeared(self):
        d, _, p, _ = self.preview()
        old = self.keep(p, "原件四边")
        self.assertIsNotNone(old, p.status.text())
        d.close()
        # Independently reset source geometry while retaining the now stale declaration.
        self.c.document.edit(replace(self.c.document.drawing, entities=()))
        self.c._changed()
        _, _, p, _ = self.preview()
        before = self.state()
        for name in ("另一个名称", "原件四边"):
            self.assertEqual(self.keep(p, name), old)
            self.assertIn("PROJECT_RECTANGLE_PLAN_EXISTS", p.status.text())
            self.assertEqual(self.state(), before)

    def test_view_input_name_and_tab_aba_during_recomputation_reject_before_edit(self):
        _, ui, p, _ = self.preview()
        before = self.state()
        for change in ("name", "input", "tab", "cancel"):
            if p.page is None:
                self.stage(p)
                p.compute_button.click()
            original = rectangle_contour_plan.create

            def interrupt(*args):
                result = original(*args)
                if change == "name":
                    p.plan_name.setText("别名")
                    p.plan_name.setText("木牌外框")
                elif change == "input":
                    f = p.setup.fields["Depth"]
                    value = f.text()
                    f.setText("2.125")
                    f.setText(value)
                elif change == "tab":
                    ui.tabs.setCurrentWidget(ui.dxf)
                    ui.tabs.setCurrentWidget(p)
                else:
                    p.retire()
                return result

            with (patch.object(rectangle_contour_plan, "create", side_effect=interrupt),
                  patch.object(self.c.document, "edit", side_effect=AssertionError("stale view wrote"))):
                self.assertIsNone(self.keep(p))
            self.assertEqual(self.state(), before)
            self.assertNotIn("已在工程内存", p.status.text())

    def test_selection_aba_just_before_commit_never_writes_after_retirement(self):
        _, ui, p, ids = self.preview()
        doc = self.c.document
        before = doc.drawing
        original = rectangle_contour_plan.create

        def switch_selection(*args):
            value = original(*args)
            self.c.select_entities([ids[0]])
            self.c.select_entities([])
            return value

        with patch.object(rectangle_contour_plan, "create", side_effect=switch_selection):
            self.assertIsNone(self.keep(p))
        self.assertIs(doc.drawing, before)
        self.assertIsNone(ui.result)
        self.assertNotIn("已在工程内存", p.status.text())

    def test_change_during_postcommit_readback_never_labels_an_old_plan_current(self):
        _, _, p, _ = self.preview()
        original = self.c.inspect_project_rectangle_contour_plan

        def undo_during_read(*args, **kwargs):
            result = original(*args, **kwargs)
            self.c.undo(**self.c.guard())
            return result

        p.plan_name.setText("可能立即撤销")
        with patch.object(self.c, "inspect_project_rectangle_contour_plan", side_effect=undo_during_read):
            p.keep_button.click()
        self.assertIsNone(self.c.document.drawing.rectangle_contour_plan)
        self.assertIsNone(p.page)
        self.assertFalse(p.keep_button.isEnabled())
        self.assertNotIn("已在工程内存", p.status.text())

    def test_commit_never_claimed_from_an_unreadable_or_nonmatching_result(self):
        _, _, p, _ = self.preview()
        p.plan_name.setText("读回前不是成功")
        with patch.object(self.c, "inspect_project_rectangle_contour_plan",
                          side_effect=WorkbenchError("READ_ERROR", "测试：读回不可用")):
            p.keep_button.click()
        self.assertEqual(self.c.document.drawing.rectangle_contour_plan.name, "读回前不是成功")
        self.assertIsNone(p.page)
        self.assertFalse(p.keep_button.isEnabled())
        self.assertIn("READ_ERROR", p.status.text())
        self.assertNotIn("已在工程内存", p.status.text())

    def test_nested_click_and_name_aba_during_initial_receipt_read_do_not_commit(self):
        _, _, p, _ = self.preview()
        before = self.state()
        original = self.c.read_chinese_drawing_result
        p.plan_name.setText("名称甲")

        def interrupt(**kwargs):
            p.plan_name.setText("名称乙")
            p.keep_button.clicked.emit()
            p.plan_name.setText("名称甲")
            return original(**kwargs)

        with (patch.object(self.c, "read_chinese_drawing_result", side_effect=interrupt) as read,
              patch.object(self.c.document, "edit", side_effect=AssertionError("reentered before initial check"))):
            p.keep_button.click()
        read.assert_called_once()
        self.assertEqual(self.state(), before)
        self.assertIsNone(p.page)
        self.assertNotIn("已在工程内存", p.status.text())
