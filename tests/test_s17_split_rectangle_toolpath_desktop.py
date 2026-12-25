"""Real split-contour Qt entry, original edges, and explicit v21 declaration handoff."""

from dataclasses import replace
import json
from math import cos, radians, sin
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QFileDialog, QPushButton

from engraving import storage
from engraving.capsule_contour_panel import MENU_TITLE as CAPSULE_MENU_TITLE
from engraving.capsule_contour_panel import RECTANGLE_DIALOG_TITLE, RECTANGLE_MENU_TITLE
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as desktop
import test_s17_split_capsule_toolpath_desktop as capsule
import test_s17_split_rectangle_toolpath as core
import test_s30_chinese_edit_desktop as edit_desktop
from test_s30_chinese_edit_task import moving, receipt


class SplitRectangleDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    action = edit_desktop.ChineseEditDesktopTests.action
    tool = capsule.SplitCapsuleDesktopTests.tool
    fixture = core.SplitRectangleToolpathTests.fixture
    request = core.SplitRectangleToolpathTests.request
    state = core.SplitRectangleToolpathTests.state
    combo = capsule.SplitCapsuleDesktopTests.combo
    button = capsule.SplitCapsuleDesktopTests.button
    line = capsule.SplitCapsuleDesktopTests.line
    text = capsule.SplitCapsuleDesktopTests.text
    rows = capsule.SplitCapsuleDesktopTests.rows
    blank = capsule.SplitCapsuleDesktopTests.blank
    fill = capsule.SplitCapsuleDesktopTests.fill

    def setUp(self):
        desktop.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.workspace)

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, "rectangleContour" + key)

    def open(self):
        self.action(RECTANGLE_MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), RECTANGLE_DIALOG_TITLE)
        self.assertEqual(dialog.objectName(), "rectangleContourDialog")
        return dialog

    def choose_layer(self, dialog, level, action_count):
        layer = self.combo(dialog, "Layer")
        layer.setCurrentIndex(layer.findData(level))
        self.assertEqual(self.rows(dialog).rowCount(), action_count)

    def check_page(self, dialog, page):
        source = {row["action_index"]: row for row in page["cut_sources"]}
        table = self.rows(dialog)
        self.assertEqual(table.rowCount(), len(page["steps"]))
        actual = self.window.canvas._preview
        cuts = [row for row in page["steps"] if row["motion"] == "cut"]
        self.assertEqual(len(actual), len(cuts))
        origin = page["frame"]["origin_drawing_xy_mm"]

        def scene(xyz):
            return xyz[0] + origin[0], -(xyz[1] + origin[1])

        for i, row in enumerate(page["steps"]):
            self.assertEqual(table.item(i, 0).text(), str(row["index"]))
            if row["motion"] != "cut":
                self.assertIn("非切段", table.item(i, 2).text())
                self.assertIn("垂直", table.item(i, 1).text())
                continue
            path = actual[i - 1]
            start, end = scene(row["start_mm"]), scene(row["end_mm"])
            a, b = path.elementAt(0), path.currentPosition()
            description = table.item(i, 2).text()
            entries = source[row["index"]]
            for index, key, reverse in zip(entries["edge_indices"], entries["entity_ids"], entries["reversals"], strict=True):
                self.assertIn(f'第 {index+1} 件 · "{key}" · {"反向" if reverse else "原向"}', description)
            if row["type"] == "arc":
                self.assertEqual(len(entries["entity_ids"]), 2)
                self.assertIn(f"{row['sweep_deg']:+g}°", table.item(i, 1).text())
                self.assertGreater(path.elementCount(), 2)  # native Qt curve elements, not a two-point chord
                angle = radians(row["start_angle_deg"] + row["sweep_deg"] / 2)
                cx, cy = scene(row["center_mm"])
                radius = row["radius_mm"]
                middle = path.pointAtPercent(.5)
                self.assertAlmostEqual(middle.x(), cx + radius*cos(angle), delta=1e-5)
                self.assertAlmostEqual(middle.y(), cy - radius*sin(angle), delta=1e-5)
                if row["sweep_deg"] < 0:  # drawing Arc stores the same locus CCW
                    start, end = end, start
            else:
                self.assertEqual(path.elementCount(), 2)
                self.assertEqual(len(entries["entity_ids"]), 1)
            self.assertAlmostEqual(a.x, start[0], delta=1e-8)
            self.assertAlmostEqual(a.y, start[1], delta=1e-8)
            self.assertAlmostEqual(b.x(), end[0], delta=1e-8)
            self.assertAlmostEqual(b.y(), end[1], delta=1e-8)
        locate = next((i for i, r in enumerate(page["steps"]) if r["type"] == "arc"), 1)
        table.scrollToItem(table.item(locate, 2))
        self.app.processEvents()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(table.item(locate, 2)).center())
        motion = page["steps"][locate]
        text = self.text(dialog, "Detail")
        for value in (str(tuple(motion["start_mm"])), str(tuple(motion["end_mm"])), *source[motion["index"]]["entity_ids"]):
            self.assertIn(value, text)
        if motion["type"] == "arc":
            for value in (str(tuple(motion["center_mm"])), f"{motion['sweep_deg']:+g}°", "外补偿真四分之一圆弧"):
                self.assertIn(value, text)

    def case(self, *, offset, reflect, side, intent):
        source, _ = self.fixture(offset, reflect=reflect)
        chosen = source[2:] + source[:2] if reflect else source[1:] + source[:1]
        args = self.request(chosen, origin=(offset[0]+1.125, offset[1]-4.25), side=side, intent=intent)
        fake = self.c.create_arc([1., 0.], [1., 1.], [0., 1.], **self.c.guard())["entity_id"]
        self.c.select_entities([e["entity_id"] for e in source[::-1]])
        args |= self.c.guard()
        self.window.canvas.fit_all()
        state = self.state()
        canvas = self.window.canvas
        transform, scene = canvas.transform(), tuple(canvas.scene().items())
        dialog = self.open()
        self.blank(dialog)
        for i in range(1, 5):
            picker = self.combo(dialog, f"Edge{i}")
            self.assertIsNone(self.combo(dialog, f"Reverse{i}").currentData())
            self.assertEqual((picker.currentIndex(), picker.currentText(), picker.findData(fake)), (-1, "", -1))
        for key in ("Compensation", "Intent", "Sources"):
            self.assertIsNone(self.combo(dialog, key).currentData())
        self.assertEqual(self.line(dialog, "OriginX").text(), "")
        self.assertEqual(self.line(dialog, "PlanName").text(), "")
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        self.assertIsNone(self.button(dialog, "Save"))
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.fill(dialog, args)
        stride = 10 if side == "outside" else 6
        first = self.tool(core._TOOL, args | {"limit": stride})
        last = self.tool(core._TOOL, args | {"offset": stride*2, "limit": stride, "model_hash": first["model_hash"]})
        with (patch.object(self.c, "_rectangle_contour_toolpath_snapshot",
                           wraps=self.c._rectangle_contour_toolpath_snapshot) as freeze,
              patch.object(self.c, "_capsule_contour_toolpath_snapshot", side_effect=AssertionError("wrong source")),
              patch.object(self.c, "_confirm_project_capsule_contour_plan", side_effect=AssertionError("rectangle stored"))):
            QTest.keyClick(self.line(dialog, "OriginX"), Qt.Key.Key_Return)
            freeze.assert_not_called()
            QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
            freeze.assert_called_once_with(**args)
            self.assertEqual(self.combo(dialog, "Layer").count(), 4)
            self.assertIsNone(self.combo(dialog, "Layer").currentData())
            self.assertFalse(canvas._preview)
            self.assertIn(first["model_hash"], self.text(dialog, "Summary"))
            self.assertIn("四个真四分之一圆弧" if side == "outside" else "交点转角", self.text(dialog, "Summary"))
            self.assertIn("到声明料底" if intent == "through_cut" else "普通轮廓", self.text(dialog, "Summary"))
            self.choose_layer(dialog, 0, stride)
            self.check_page(dialog, first)
            self.choose_layer(dialog, 2, stride)
            self.check_page(dialog, last)
            freeze.assert_called_once()
        self.assertEqual(canvas.transform(), transform)
        self.assertEqual(tuple(canvas.scene().items()), scene)
        self.assertFalse(canvas._cam_paths)
        self.assertEqual(self.state(), state)
        dialog.close()
        self.blank(dialog)
        self.assertEqual(self.state(), state)

    def test_actual_menu_near_positive_quarters_and_pair_original_ids(self):
        self.case(offset=(12.75, -4.625), reflect=False, side="outside", intent="profile")

    def test_actual_menu_far_mirrored_negative_quarters(self):
        self.case(offset=(608_524.875, -401_721.625), reflect=True, side="outside", intent="profile")

    def test_actual_menu_far_mirrored_inset_miters_and_declared_bottom(self):
        self.case(offset=(-545_120.125, 692_214.625), reflect=True, side="inside", intent="through_cut")

    def test_two_sizes_late_input_layer_hiding_wrong_sources_and_command_switch(self):
        edges, _ = self.fixture()
        args = self.request(edges)
        c = self.c
        before = self.state()
        dialog = self.open()
        self.fill(dialog, args)
        go, layer = self.button(dialog, "Prepare"), self.combo(dialog, "Layer")
        go.click()
        self.choose_layer(dialog, 0, 10)
        comp = self.combo(dialog, "Compensation")
        comp.setCurrentIndex(comp.findData("inside"))
        self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 1, 6)
        self.line(dialog, "Diameter").setText("20")
        go.click()
        self.blank(dialog)
        self.assertIn("OFFSET_COLLAPSE", self.text(dialog, "Status"))
        self.line(dialog, "Diameter").setText("3.75")
        reverse = self.combo(dialog, "Reverse1")
        original = reverse.currentIndex()
        reverse.setCurrentIndex(3-original)
        go.click()
        self.blank(dialog)
        self.assertIn("INVALID_RECTANGLE_PROFILE_CHAIN", self.text(dialog, "Status"))
        reverse.setCurrentIndex(original)
        comp.setCurrentIndex(comp.findData("outside"))
        actual = c._rectangle_contour_toolpath_snapshot

        def late_input(**config):
            frozen = actual(**config)
            datum = self.line(dialog, "OriginX")
            original_text = datum.text()
            datum.setText("1.125")
            datum.setText(original_text)
            return frozen

        with patch.object(c, "_rectangle_contour_toolpath_snapshot", side_effect=late_input):
            go.click()
            self.blank(dialog)
        go.click()

        def fake_corner(**config):
            op, report, labels = actual(**config)
            ids = labels[1]["entity_ids"]
            return op, report, [labels[0], labels[1] | {"entity_ids": ids[::-1]}, *labels[2:]]

        with patch.object(c, "_rectangle_contour_toolpath_snapshot", side_effect=fake_corner):
            go.click()
            self.blank(dialog)
            self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))
        go.click()
        page = c._page_rectangle_contour_toolpath

        def bad_page(*a):
            good = page(*a)
            return good | {"steps": [*good["steps"][:-1], good["steps"][-1] | {"motion": "cut"}]}

        with patch.object(c, "_page_rectangle_contour_toolpath", side_effect=bad_page):
            layer.setCurrentIndex(1)
            self.assertFalse(self.window.canvas._preview)
            self.assertEqual(self.rows(dialog).rowCount(), 0)
            self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))

        def after_hide(*a):
            good = page(*a)
            dialog.hide()
            dialog.show()
            return good

        with patch.object(c, "_page_rectangle_contour_toolpath", side_effect=after_hide):
            layer.setCurrentIndex(2)
            self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 0, 10)
        self.window.showMinimized()
        self.app.processEvents()
        self.blank(dialog)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 0, 10)
        self.action(CAPSULE_MENU_TITLE).trigger()
        self.assertFalse(self.window.canvas._preview)
        self.assertIsNotNone(self.window._operation_form.findChild(QPushButton, "capsuleContourPlanPrepare"))
        self.assertEqual(self.state(), before)

    def test_selection_and_drawing_aba_and_escape_dont_keep_overlay_or_rows(self):
        edges, _ = self.fixture()
        args = self.request(edges)
        c = self.c

        def start():
            dialog = self.open()
            self.fill(dialog, args)
            self.button(dialog, "Prepare").click()
            self.choose_layer(dialog, 0, 10)
            return dialog

        dialog = start()
        original = list(c.document.selection)
        c.select_entities([edges[0]["entity_id"]])
        c.select_entities(original)
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        dialog.close()

        dialog = start()
        before = self.state()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.blank(dialog)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.state(), before)

        dialog = start()
        self.c.update_layer(core._LAYERS[3], off=True, **c.guard())
        self.c.undo(**c.guard())
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertFalse(self.window.canvas._cam_paths)

    def archive_fields(self, dialog):
        return (self.line(dialog, "PlanName"), self.button(dialog, "PlanPrepare"),
                self.button(dialog, "PlanConfirm"))

    def plan_preview(self, edges, *, name="普通进口图四线", **kwargs):
        dialog = self.open()
        self.fill(dialog, self.request(edges, **kwargs))
        self.button(dialog, "Prepare").click()
        self.choose_layer(dialog, 0, 6 if kwargs.get("side") == "inside" else 10)
        label, stage, confirm = self.archive_fields(dialog)
        label.setText(name)
        self.assertTrue(stage.isEnabled())
        self.assertFalse(confirm.isVisible())
        return dialog, label, stage, confirm

    def test_actual_imported_design_edit_readback_to_original_rectangle_archive_and_reopen(self):
        c = self.c
        edges, _ = self.fixture()
        keys = [edge["entity_id"] for edge in edges]
        prior_rows = [c.get_entity(c.document.id, key) for key in keys]
        twin = c.create_line([-6.25, 2.5], [25.375, 2.5], **c.guard())["entity_id"]
        circle = c.create_circle([3., 10.], 2., **c.guard())["entity_id"]
        c.select_entities([twin, circle])
        _, editor = edit_desktop.ChineseEditDesktopTests.open(self)
        preview = edit_desktop.ChineseEditDesktopTests.load(
            self, editor, "；".join(moving(key, "+1", "-2") for key in keys))
        self.assertIsNotNone(preview)
        editor.confirm_button.click()
        self.assertEqual(editor.result["readback_status"], "current")
        lookup = c.read_chinese_edit_result
        with patch.object(c, "read_chinese_edit_result", wraps=lookup) as read:
            editor.read_button.click()
            read.assert_called_once_with(**receipt(editor.result))
        self.assertEqual(editor.result["affected_entity_ids"], keys)
        self.assertEqual([item["entity_id"] for item in editor.result["entities"]], keys)
        for before, after in zip(prior_rows, editor.result["entities"], strict=True):
            self.assertEqual(after["geometry"]["start"], [before["start"][0] + 1., before["start"][1] - 2.])
            self.assertEqual(after["geometry"]["end"], [before["end"][0] + 1., before["end"][1] - 2.])
        self.assertEqual(c.get_entity(c.document.id, keys[0])["start"], c.get_entity(c.document.id, twin)["start"])
        self.assertEqual(c.get_entity(c.document.id, keys[0])["end"], c.get_entity(c.document.id, twin)["end"])
        self.assertEqual(c.document.selection, (twin, circle))

        dialog = self.open()
        self.assertIsNone(self.combo(dialog, "Edge1").currentData())  # no automatic handoff from selected objects
        args = self.request(edges, origin=(2., -1.))
        self.fill(dialog, args)
        name, stage, confirm = self.archive_fields(dialog)
        name.setText("导入图纸·四条边")
        self.assertFalse(stage.isEnabled())
        before = self.state()
        self.button(dialog, "Prepare").click()
        self.assertFalse(stage.isEnabled())  # must view one real S17 layer
        confirm.clicked.emit()
        self.assertEqual(self.state(), before)
        self.choose_layer(dialog, 1, 10)
        full = c.preview_rectangle_contour_toolpath(limit=100, **args)
        self.assertTrue(stage.isEnabled())
        stage.click()
        self.assertIn(name.text(), self.text(dialog, "PlanStatus"))
        self.assertIn(full["model_hash"], self.text(dialog, "PlanStatus"))
        self.assertTrue(confirm.isEnabled())
        self.assertEqual(self.state(), before)
        write = c._confirm_project_rectangle_contour_plan
        with (patch.object(storage, "save_project", side_effect=AssertionError("implicit disk write")),
              patch.object(c, "_confirm_project_rectangle_contour_plan", wraps=write) as confirm_command):
            confirm.click()
            confirm.clicked.emit()
            confirm_command.assert_called_once()
        self.assertIn("已在工程内存存入方案", self.text(dialog, "PlanStatus"))
        plan = c.inspect_project_rectangle_contour_plan(**c.guard())["plan"]
        self.assertEqual((plan["name"], plan["recipe"]["edges"]), ("导入图纸·四条边", edges))
        self.assertEqual(set(plan["source_geometry"]), set(keys))
        self.assertFalse(set(plan["source_geometry"]) & {twin, circle})
        self.assertEqual(c.document.drawing, replace(before[1], rectangle_contour_plan=c.document.drawing.rectangle_contour_plan))
        self.assertEqual(self.state()[2:4], before[2:4])
        self.assertEqual(self.state()[-1], before[-1])
        self.assertEqual(c.document.revision, before[0]["revision"] + 1)
        c.undo(**c.guard())
        self.assertIs(c.document.drawing, before[1])
        c.redo(**c.guard())
        self.assertEqual(c.inspect_project_rectangle_contour_plan(**c.guard())["plan"], plan)
        dialog.close()

        target = self.workspace / "明确原边.cad.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.action("另存为").trigger()
        self.assertTrue(target.is_file())
        persisted = json.loads(target.read_bytes())
        self.assertEqual(persisted["schema_version"], 21)
        self.assertEqual(persisted["rectangle_contour_plan"], plan)
        self.assertTrue({"steps", "model_hash", "preview", "program"}.isdisjoint(plan))
        old = c.document
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(target), "")):
            self.action("打开工程").trigger()
        self.assertIsNot(c.document, old)
        reopened = c.read_project_rectangle_contour_plan(plan["id"], plan["name"], plan["record_hash"],
                                                        limit=100, **c.guard())
        self.assertEqual(reopened["steps"], full["steps"])
        self.assertEqual(reopened["cut_sources"], full["cut_sources"])

    def test_name_layer_and_input_aba_never_reuse_old_confirmation(self):
        edges, _ = self.fixture()
        dialog, name, stage, confirm = self.plan_preview(edges)
        c = self.c
        before = self.state()
        with patch.object(c, "_confirm_project_rectangle_contour_plan",
                          side_effect=AssertionError("stale confirmation reached the writer")):
            stage.click()
            original = name.text()
            name.setText("另外名字")
            name.setText(original)
            self.assertFalse(confirm.isEnabled())
            confirm.clicked.emit()
            stage.click()
            self.choose_layer(dialog, 1, 10)
            self.choose_layer(dialog, 0, 10)
            self.assertFalse(confirm.isEnabled())
            confirm.clicked.emit()
            stage.click()
            diameter = self.line(dialog, "Diameter")
            original = diameter.text()
            diameter.setText("4.0")
            diameter.setText(original)
            self.blank(dialog)
            self.assertFalse(confirm.isEnabled())
            confirm.clicked.emit()
        self.assertEqual(self.state(), before)

    def test_late_selection_aba_during_full_recompute_keeps_original_and_disk(self):
        edges, _ = self.fixture()
        dialog, _, stage, confirm = self.plan_preview(edges)
        c = self.c
        stage.click()
        before = self.state()
        compute = c._rectangle_contour_toolpath_snapshot

        def recalculate(*args, **kwargs):
            result = compute(*args, **kwargs)
            c.select_entities([edges[0]["entity_id"]])
            c.select_entities(list(before[2]))
            return result

        with patch.object(c, "_rectangle_contour_toolpath_snapshot", side_effect=recalculate) as compute_spy:
            confirm.click()
            confirm.clicked.emit()
            compute_spy.assert_called_once()
        after = self.state()
        self.assertEqual(after[:3], before[:3])
        self.assertGreater(after[3], before[3])
        self.assertEqual(after[4:], before[4:])
        self.blank(dialog)
        self.assertFalse(confirm.isEnabled())

    def test_changed_page_evidence_during_archive_preparation_does_not_stage(self):
        c = self.c
        edges, _ = self.fixture()
        dialog = self.open()
        self.fill(dialog, self.request(edges))
        self.button(dialog, "Prepare").click()
        page, layer = c._page_rectangle_contour_toolpath, []

        def track(*args):
            result = page(*args)
            layer.append(result)
            return result

        with patch.object(c, "_page_rectangle_contour_toolpath", side_effect=track):
            self.choose_layer(dialog, 0, 10)
        name, stage, confirm = self.archive_fields(dialog)
        name.setText("不存变化的证据")
        before = self.state()
        inspect = c.inspect_project_rectangle_contour_plan

        def change_after_inspect(**guard):
            result = inspect(**guard)
            layer[0]["offset"] += 1
            return result

        with patch.object(c, "inspect_project_rectangle_contour_plan", side_effect=change_after_inspect):
            stage.click()
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "PlanStatus"))
        self.assertFalse(confirm.isEnabled())
        confirm.clicked.emit()
        self.assertEqual(self.state(), before)

    def test_slot_occupied_refuses_same_name_and_changed_recipe(self):
        edges, _ = self.fixture()
        original_name = "已有声明"
        dialog, _, stage, confirm = self.plan_preview(edges, name=original_name)
        stage.click()
        confirm.click()
        dialog.close()
        before = self.state()
        for name, side in ((original_name, "outside"), (original_name, "inside"), ("新名称", "inside")):
            with self.subTest(name=name, side=side):
                dialog, _, stage, confirm = self.plan_preview(edges, name=name, side=side)
                stage.click()
                self.assertIn("PROJECT_RECTANGLE_PLAN_EXISTS", self.text(dialog, "PlanStatus"))
                self.assertFalse(confirm.isVisible())
                confirm.clicked.emit()
                self.assertEqual(self.state(), before)
                dialog.close()

    def test_failed_postcommit_readback_warns_without_retry_or_overwrite(self):
        edges, _ = self.fixture()
        dialog, _, stage, confirm = self.plan_preview(edges)
        c = self.c
        stage.click()
        old = c.document.drawing
        version = c.document.revision
        inspect = c.inspect_project_rectangle_contour_plan
        with (patch.object(c, "inspect_project_rectangle_contour_plan",
                           side_effect=WorkbenchError("FAIL_READBACK", "synthetic view read failure")) as spy,
              patch.object(c, "_confirm_project_rectangle_contour_plan",
                           wraps=c._confirm_project_rectangle_contour_plan) as confirm_command):
            confirm.click()
            confirm.clicked.emit()
            spy.assert_called_once()
            confirm_command.assert_called_once()
        self.assertIn("不要重复确认", self.text(dialog, "PlanStatus"))
        self.assertNotIn("已在工程内存存入方案", self.text(dialog, "PlanStatus"))
        self.assertEqual(c.document.revision, version + 1)
        self.assertEqual(inspect(**c.guard())["status"], "ready_to_recalculate")
        self.assertEqual(replace(c.document.drawing, rectangle_contour_plan=None), old)


if __name__ == "__main__":
    unittest.main()
