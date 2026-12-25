"""Real Qt actions, original S17 proof, named S21 archive and registered MCP."""

import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QPlainTextEdit

from engraving.capsule_contour_panel import SAVED_DIALOG_TITLE, SAVED_MENU_TITLE
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
import test_s17_split_capsule_toolpath_desktop as old

_INSPECT = "inspect_project_capsule_contour_plan"
_READ = "read_project_capsule_contour_plan"


class CapsulePlanDesktopTests(unittest.TestCase):
    setUpClass = classmethod(old.SplitCapsuleDesktopTests.setUpClass.__func__)
    action = old.SplitCapsuleDesktopTests.action
    setUp = old.SplitCapsuleDesktopTests.setUp
    tool = old.SplitCapsuleDesktopTests.tool
    fixture = old.SplitCapsuleDesktopTests.fixture
    request = old.SplitCapsuleDesktopTests.request
    spec = old.SplitCapsuleDesktopTests.spec
    state = old.SplitCapsuleDesktopTests.state
    open = old.SplitCapsuleDesktopTests.open
    combo = old.SplitCapsuleDesktopTests.combo
    button = old.SplitCapsuleDesktopTests.button
    line = old.SplitCapsuleDesktopTests.line
    text = old.SplitCapsuleDesktopTests.text
    rows = old.SplitCapsuleDesktopTests.rows
    fill = old.SplitCapsuleDesktopTests.fill
    blank = old.SplitCapsuleDesktopTests.blank
    choose_layer = old.SplitCapsuleDesktopTests.choose_layer
    check_layer_parity = old.SplitCapsuleDesktopTests.check_layer_parity
    check_true_overlay = old.SplitCapsuleDesktopTests.check_true_overlay

    @staticmethod
    def widget(dialog, cls, key):
        prefix = "capsuleContourSaved" if dialog.objectName() == "capsuleContourSavedDialog" else "capsuleContour"
        return dialog.findChild(cls, prefix + key)

    def click(self, dialog, key):
        widget = self.button(dialog, key)
        self.assertTrue(widget.isVisible() and widget.isEnabled(), key)
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def slot(self):
        return self.tool(_INSPECT, self.c.guard())

    def stored(self, dialog):
        return self.widget(dialog, QPlainTextEdit, "Metadata").toPlainText()

    def saved_view(self):
        self.action(SAVED_MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), SAVED_DIALOG_TITLE)
        self.assertEqual(self.stored(dialog), "")
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.blank(dialog)
        return dialog

    def displayed_request(self, mirrored=False):
        anchor = (413637.75, -371464.625) if mirrored else (21.375, -10.125)
        matrix = ((0, 1), (1, 0)) if mirrored else ((1, 0), (0, 1))
        edges, _, _ = self.fixture(anchor, matrix, mirrored=mirrored)
        if mirrored:
            edges = edges[2:] + edges[:2]
        origin = anchor[0] - 1.625, anchor[1] + 3.25
        return self.request(edges, self.spec(origin, "inside" if mirrored else "outside"))

    def store_preview(self, request, name, ask_only=False):
        dialog = self.open()
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.assertEqual(self.line(dialog, "PlanName").text(), "")
        self.fill(dialog, request)
        self.line(dialog, "PlanName").setText(name)
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        self.click(dialog, "Prepare")
        self.click(dialog, "PlanPrepare")
        if not ask_only:
            self.click(dialog, "PlanConfirm")
        return dialog

    def file_action(self, label):
        menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "文件")
        return next(action for action in menu.actions() if action.text() == label)

    def identity(self, record):
        return {"plan_id": record["id"], "name": record["name"],
                "record_hash": record["record_hash"], **self.c.guard()}

    def test_real_near_or_mirrored_r12_gui_store_save_reopen_and_mcp_layer_parity(self):
        c = self.c
        for mirrored in (False, True):
            with self.subTest(mirrored=mirrored):
                request = self.displayed_request(mirrored)
                selected = [request["edges"][2]["entity_id"]]
                c.select_entities(selected)
                files = self.state()[-1]
                source = self.tool(old.core._TOOL, request | {"limit": 6})
                name = "镜像 <b>长圆" if mirrored else "外补 长圆"
                dialog = self.store_preview(request, name, ask_only=True)
                self.assertIn(source["model_hash"], self.text(dialog, "Summary"))
                self.assertEqual(self.slot()["status"], "empty")
                self.assertEqual(self.state()[-1], files)
                self.click(dialog, "PlanConfirm")
                plan = self.slot()["plan"]
                self.assertEqual(plan["name"], name)
                self.assertEqual(plan["recipe"]["edges"], request["edges"])
                self.assertIn("未写盘", self.text(dialog, "PlanStatus"))
                self.assertEqual(c.document.selection, tuple(selected))
                self.assertEqual(self.state()[-1], files)
                self.assertEqual(self.tool("cam_list", {"document_id": c.document.id})["operations"], [])
                self.assertFalse(self.button(dialog, "PlanConfirm").isEnabled())
                path = "镜像 四件.cad.json" if mirrored else "近处 四件.cad.json"
                chosen = self.folder / path
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(chosen), "")):
                    self.file_action("另存为").trigger()
                    saved_bytes = chosen.read_bytes()
                    self.assertEqual(json.loads(saved_bytes)["schema_version"], 14)
                    with patch.object(self.window, "show_error") as error:
                        self.file_action("另存为").trigger()
                        self.assertEqual(error.call_args.args[0].code, "OUTPUT_EXISTS")
                self.assertEqual(chosen.read_bytes(), saved_bytes)
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(chosen), "")):
                    self.file_action("打开工程").trigger()
                self.assertNotEqual(c.document.id, request["document_id"])

                before = self.state()
                dialog = self.saved_view()
                with patch.object(c, "_project_capsule_contour_plan_snapshot", wraps=c._project_capsule_contour_plan_snapshot) as build:
                    self.click(dialog, "Inspect")
                    self.assertIn(name, self.stored(dialog))
                    self.assertIn(plan["record_hash"], self.stored(dialog))
                    previous = -1
                    for index, edge in enumerate(request["edges"], 1):
                        found = self.stored(dialog).find(edge["entity_id"])
                        self.assertGreater(found, previous)
                        self.assertIn(f"第 {index} 件", self.stored(dialog))
                        previous = found
                    self.blank(dialog)
                    build.assert_not_called()
                    self.click(dialog, "Recalculate")
                    build.assert_called_once_with(**self.identity(plan))
                    self.assertEqual(self.combo(dialog, "Layer").count(), 4)
                    actual_layers = []
                    actual_detail = []
                    for level in (0, 2):
                        self.choose_layer(dialog, level)
                        actual_layers.append(tuple(self.rows(dialog).item(row, 0).text() for row in range(6)))
                        actual_detail.append(self.text(dialog, "Summary"))
                    build.assert_called_once()
                shared = self.tool(_READ, self.identity(plan) | {"limit": 6})
                later = self.tool(_READ, self.identity(plan) | {"offset": 12, "limit": 6, "review_hash": shared["review_hash"]})
                for index, (report, level) in enumerate(((shared, 0), (later, 2))):
                    self.assertIn(report["review_hash"], actual_detail[index])
                    self.assertEqual(tuple(str(step["index"]) for step in report["steps"]), actual_layers[index])
                    self.choose_layer(dialog, level)
                    self.check_layer_parity(dialog, report)
                self.assertEqual(shared["steps"], source["steps"])
                self.assertEqual(shared["cut_sources"], source["cut_sources"])
                self.assertEqual(self.state(), before)

    def test_replace_and_remove_are_separate_compare_and_set_with_cancel_undo(self):
        c = self.c
        request = self.displayed_request()
        self.store_preview(request, "第一份留档")
        created = self.slot()["plan"]
        request = self.request(request["edges"], request["spec"] | {"compensation": "inside"})
        before = self.state()
        dialog = self.store_preview(request, "替换轮廓", ask_only=True)
        self.assertIn("第一份留档", self.text(dialog, "PlanStatus"))
        self.assertIn(created["record_hash"], self.text(dialog, "PlanStatus"))
        self.assertEqual(self.state(), before)
        self.click(dialog, "PlanCancel")
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.assertEqual(self.state(), before)
        self.click(dialog, "PlanPrepare")
        self.click(dialog, "PlanConfirm")
        replacement = self.slot()["plan"]
        self.assertEqual(replacement["id"], created["id"])
        self.assertEqual(replacement["name"], "替换轮廓")
        self.assertNotEqual(replacement["record_hash"], created["record_hash"])
        c.undo(**c.guard())
        self.assertEqual(self.slot()["plan"], created)
        c.redo(**c.guard())
        self.assertEqual(self.slot()["plan"], replacement)

        dialog = self.saved_view()
        self.click(dialog, "Inspect")
        self.click(dialog, "PrepareRemove")
        self.assertIn(replacement["record_hash"], self.text(dialog, "Status"))
        self.assertEqual(self.slot()["plan"], replacement)
        self.click(dialog, "Cancel")
        self.assertEqual(self.slot()["plan"], replacement)
        self.click(dialog, "PrepareRemove")
        self.click(dialog, "Confirm")
        self.assertIn("未写盘", self.text(dialog, "Status"))
        self.assertEqual(self.slot()["status"], "empty")
        c.undo(**c.guard())
        self.assertEqual(self.slot()["plan"], replacement)
        self.assertEqual(self.state()[-1], before[-1])

    def test_late_confirm_inspect_recompute_page_and_source_invalidations_leave_no_review(self):
        c = self.c
        request = self.displayed_request(mirrored=True)
        dialog = self.store_preview(request, "暂时试算", ask_only=True)
        original = self.state()

        def hide_reopen():
            dialog.hide()
            dialog.show()

        real = c._capsule_contour_toolpath_snapshot

        def late_confirmation(*args, **kwargs):
            result = real(*args, **kwargs)
            hide_reopen()
            return result

        def renamed_during_confirmation(*args, **kwargs):
            result = real(*args, **kwargs)
            name = self.line(dialog, "PlanName")
            previous = name.text()
            name.setText("改名又改回")
            name.setText(previous)
            return result

        with patch.object(c, "_capsule_contour_toolpath_snapshot", side_effect=renamed_during_confirmation):
            self.click(dialog, "PlanConfirm")
        self.assertEqual(self.state(), original)
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.click(dialog, "PlanPrepare")
        with patch.object(c, "_capsule_contour_toolpath_snapshot", side_effect=late_confirmation):
            self.click(dialog, "PlanConfirm")
        self.assertEqual(self.state(), original)
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.blank(dialog)

        dialog = self.store_preview(request, "有意保留")
        plan = self.slot()["plan"]
        before = self.state()
        dialog = self.saved_view()
        real_inspect = c.inspect_project_capsule_contour_plan

        def late_inspect(*args, **kwargs):
            result = real_inspect(*args, **kwargs)
            hide_reopen()
            return result

        with patch.object(c, "inspect_project_capsule_contour_plan", side_effect=late_inspect):
            self.click(dialog, "Inspect")
        self.assertEqual(self.stored(dialog), "")
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.click(dialog, "Inspect")
        real_review = c._project_capsule_contour_plan_snapshot

        def late_review(*args, **kwargs):
            result = real_review(*args, **kwargs)
            hide_reopen()
            return result

        with patch.object(c, "_project_capsule_contour_plan_snapshot", side_effect=late_review):
            self.click(dialog, "Recalculate")
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        real_page = c._page_project_capsule_contour_plan

        def late_page(*args, **kwargs):
            result = real_page(*args, **kwargs)
            self.action(PLANAR_MENU_TITLE).trigger()
            return result

        with patch.object(c, "_page_project_capsule_contour_plan", side_effect=late_page):
            self.combo(dialog, "Layer").setCurrentIndex(1)
        self.blank(dialog)
        self.assertEqual(self.state(), before)

        c.update_layer("Original left half", locked=True, **c.guard())
        dialog = self.saved_view()
        self.click(dialog, "Inspect")
        self.assertIn("图层已锁定", self.stored(dialog))
        self.assertIn("来源过期", self.stored(dialog))
        self.assertIn(next(row["entity_id"] for row in request["edges"]
                           if c.get_entity(c.document.id, row["entity_id"])["layer"] == "Original left half"), self.stored(dialog))
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.assertEqual(self.tool(_READ, self.identity(plan), error=True)["code"], "STALE_PROJECT_CAPSULE_PLAN_SOURCE")
        self.click(dialog, "PrepareRemove")
        c.undo(**c.guard())
        self.assertFalse(self.button(dialog, "Confirm").isVisible())
        self.assertEqual(self.stored(dialog), "")
        self.assertEqual(self.slot()["plan"], plan)
        self.assertEqual(self.state()[-1], before[-1])


if __name__ == "__main__":
    unittest.main()
