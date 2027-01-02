"""Real machining-menu v18 confirmation, ordinary project I/O and frozen S21 review."""

import json
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QMenu, QPlainTextEdit, QScrollArea

from engraving.capsule_contour_panel import CONVEX_LINE_SAVED_DIALOG_TITLE, CONVEX_LINE_SAVED_MENU_TITLE, SAVED_MENU_TITLE
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
from test_engraving_intent import mark
import test_s17_split_convex_line_toolpath_desktop as view
import test_s21_project_capsule_contour_plan_desktop as old
import test_s21_project_convex_line_contour_plan as core

_PREFIX = "convexLineContour"


class ConvexLinePlanDesktopTests(unittest.TestCase):
    shape = view.SplitConvexLineDesktopTests
    setUpClass = classmethod(shape.setUpClass.__func__)
    setUp = shape.setUp
    action = shape.action
    tool = shape.tool
    fixture = shape.fixture
    native = shape.native
    request = shape.request
    state = shape.state
    combo = shape.combo
    button = shape.button
    line = shape.line
    text = shape.text
    rows = shape.rows
    blank = shape.blank
    open = shape.open
    count = shape.count
    fill = shape.fill
    page_check = shape.page_check
    show_layer = shape.show_layer
    click = old.CapsulePlanDesktopTests.click
    file_action = old.CapsulePlanDesktopTests.file_action
    identity = old.CapsulePlanDesktopTests.identity

    @staticmethod
    def widget(dialog, cls, key):
        prefix = _PREFIX + "Saved" if dialog.objectName() == _PREFIX + "SavedDialog" else _PREFIX
        return dialog.findChild(cls, prefix + key)

    def slot(self):
        return self.tool(core._INSPECT, self.c.guard())

    def displayed(self, *, mirrored=False, inside=False):
        anchor = (604_321.625, -428_183.25) if mirrored else (15., -20.)
        edges, _ = self.fixture(core._PENTAGON if mirrored else core._TRIANGLE, anchor, mirror=mirrored)
        if mirrored:
            edges = edges[2:] + edges[:2]
        return self.request(edges, (anchor[0] + 1.25, anchor[1] - .625),
                            "inside" if inside else "outside", "through_cut" if inside else "profile")

    def preview(self, request, name, *, prepare=True, size=None):
        dialog = self.open()
        if size is not None:
            dialog.resize(*size)
        name_box = self.line(dialog, "PlanName")
        self.assertEqual(name_box.text(), "")
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.fill(dialog, request)
        name_box.setText(name)
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        self.click(dialog, "Prepare")
        if prepare:
            self.click(dialog, "PlanPrepare")
        return dialog

    def saved(self, size=None):
        action = self.action(CONVEX_LINE_SAVED_MENU_TITLE)
        self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        if size is not None:
            dialog.resize(*size)
        self.assertEqual((dialog.objectName(), dialog.windowTitle()),
                         (_PREFIX+"SavedDialog", CONVEX_LINE_SAVED_DIALOG_TITLE))
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.assertEqual(self.meta(dialog), "")
        self.blank(dialog)
        return dialog

    def meta(self, dialog):
        return self.widget(dialog, QPlainTextEdit, "Metadata").toPlainText()

    def add_capsule(self, anchor=(30., 4.)):
        x, y = anchor
        def p(dx, dy):
            return x+dx, y+dy
        parts = [("line", (p(0., 0.), p(16., 0.))), ("arc", (p(16., 0.), p(19., 3.), p(16., 6.))),
                 ("line", (p(16., 6.), p(0., 6.))), ("arc", (p(0., 6.), p(-3., 3.), p(0., 0.)))]
        edges = [dict(entity_id=getattr(self.c, f"create_{kind}")(*points, **self.c.guard())["entity_id"], reverse=False)
                 for kind, points in parts]
        request = self.request(edges, anchor, tool_diameter_mm=1.5)
        first = self.tool("preview_capsule_contour_toolpath", request | {"limit": 1})
        return self.tool("confirm_project_capsule_contour_plan", request | {
            "name": "独立旧长圆", "model_hash": first["model_hash"], "confirmed": True})["plan"]

    def test_real_r12_near_far_outer_and_inner_save_as_reopen_layers_match_mcp(self):
        c = self.c
        for i, (mirror, inside) in enumerate(((False, False), (True, False), (True, True))):
            with self.subTest(mirrored=mirror, inside=inside):
                request = self.displayed(mirrored=mirror, inside=inside)
                capsule = self.add_capsule()
                # The old slot is an independent edit, so preview against the new revision.
                request |= c.guard()
                edges = request["edges"]
                n = len(edges)
                selected = [edges[-1]["entity_id"]]
                c.select_entities(selected)
                core_report = self.tool(core._PREVIEW, request | {"limit": 1})
                stride = n*(1 if inside else 2)+2
                untouched = self.state()
                name = f"离线 <b>斜凸 {i}"
                dialog = self.preview(request, name)
                self.assertIn(core_report["model_hash"], self.text(dialog, "Summary"))
                self.assertIn(name, self.text(dialog, "PlanStatus"))
                self.assertEqual(self.slot()["status"], "empty")
                self.assertEqual(untouched, self.state())
                with patch.object(c, "_confirm_project_convex_line_contour_plan",
                                  wraps=c._confirm_project_convex_line_contour_plan) as store:
                    self.click(dialog, "PlanConfirm")
                    store.assert_called_once()
                self.assertIn("未写盘", self.text(dialog, "PlanStatus"))
                self.assertFalse(self.button(dialog, "PlanConfirm").isEnabled())
                self.assertEqual(c.document.selection, tuple(selected))
                self.assertEqual(untouched[-1], self.state()[-1])
                record = self.slot()["plan"]
                self.assertEqual((record["name"],record["recipe"]["edges"]), (name, edges))
                path = self.folder / f"正常另存 {i}.cad.json"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                    self.file_action("另存为").trigger()
                    original = path.read_bytes()
                    self.assertEqual(json.loads(original)["schema_version"], 18)
                    self.assertEqual(json.loads(original)["capsule_contour_plan"], capsule)
                    with patch.object(self.window, "show_error") as error:
                        self.file_action("另存为").trigger()
                        self.assertEqual(error.call_args.args[0].code, "OUTPUT_EXISTS")
                self.assertEqual(path.read_bytes(), original)
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                    self.file_action("打开工程").trigger()
                self.assertNotEqual(c.document.id, request["document_id"])
                before = self.state()
                first = self.tool(core._READ, self.identity(record) | {"limit": stride})
                third = self.tool(core._READ, self.identity(record) | {"offset":2*stride,"limit":stride,
                                                                        "review_hash":first["review_hash"]})
                dialog = self.saved()
                with patch.object(c, "_project_convex_line_contour_plan_snapshot",
                                  wraps=c._project_convex_line_contour_plan_snapshot) as solve:
                    self.click(dialog, "Inspect")
                    solve.assert_not_called()
                    self.assertIn(name, self.meta(dialog))
                    self.assertIn(record["record_hash"], self.meta(dialog))
                    self.assertEqual(sorted(edges, key=lambda row:self.meta(dialog).index(row["entity_id"])), edges)
                    self.assertTrue(self.button(dialog, "Recalculate").isEnabled())
                    self.blank(dialog)
                    self.click(dialog, "Recalculate")
                    solve.assert_called_once_with(**self.identity(record))
                    self.assertIn(first["review_hash"], self.text(dialog, "Summary"))
                    self.assertIn("非历史刀路", self.text(dialog, "Summary"))
                    for level, page in ((0,first),(2,third)):
                        self.show_layer(dialog, level, stride)
                        self.page_check(dialog, page)
                    solve.assert_called_once()
                self.assertEqual(before, self.state())
                self.action(SAVED_MENU_TITLE).trigger()
                self.assertEqual(self.window._operation_form.objectName(), "capsuleContourSavedDialog")
                self.assertFalse(self.window.canvas._preview)
                self.assertEqual(self.tool("inspect_project_capsule_contour_plan", c.guard())["plan"], capsule)

    def test_compact_actual_controls_reach_last_edge_and_explicit_confirm_remove_cancel_undo(self):
        c = self.c
        ring = tuple((2.*i,i*i/4.) for i in range(-7,8)) + ((0., 51.),)
        request = self.request(self.native(ring), tool_diameter_mm=1.25, depth_mm=.625)
        untouched = self.state()
        dialog = self.preview(request, "紧凑窗口末边", size=(820,460))
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), 820)
        self.assertLessEqual(dialog.height(), 460)
        scroll = self.widget(dialog, QScrollArea, "SetupScroll")
        edge = self.combo(dialog, "Edge16")
        scroll.ensureWidgetVisible(edge)
        self.assertTrue(scroll.viewport().rect().contains(edge.mapTo(scroll.viewport(), edge.rect().center())))
        for key in ("PlanName", "PlanCancel", "PlanConfirm"):
            widget = self.line(dialog, key) if key == "PlanName" else self.button(dialog, key)
            self.assertTrue(widget.isVisible())
            self.assertTrue(dialog.rect().contains(widget.mapTo(dialog, widget.rect().center())), key)
        self.click(dialog, "PlanCancel")
        self.assertEqual(untouched, self.state())
        self.click(dialog, "PlanPrepare")
        self.click(dialog, "PlanConfirm")
        first = self.slot()["plan"]
        self.assertEqual(len(first["recipe"]["edges"]), 16)
        update = self.request(request["edges"][1:] + request["edges"][:1], tool_diameter_mm=1.25, depth_mm=.625)
        dialog = self.preview(update, "改明确第一条")
        self.assertIn(first["record_hash"], self.text(dialog, "PlanStatus"))
        self.assertIn(first["id"], self.text(dialog, "PlanStatus"))
        self.assertIn(first["name"], self.text(dialog, "PlanStatus"))
        self.click(dialog, "PlanConfirm")
        record = self.slot()["plan"]
        self.assertEqual(record["id"], first["id"])
        self.assertNotEqual(record["record_hash"], first["record_hash"])
        self.c.undo(**c.guard())
        self.assertEqual(self.slot()["plan"], first)
        self.c.redo(**c.guard())
        self.assertEqual(self.slot()["plan"], record)
        dialog = self.saved(size=(820,460))
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        self.show_layer(dialog, 0, 34)
        self.assertIn("第 16 件", self.rows(dialog).item(32,2).text())
        self.click(dialog, "PrepareRemove")
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), 820)
        self.assertLessEqual(dialog.height(), 460)
        self.assertIn(record["id"], self.text(dialog, "Status"))
        self.assertIn(record["record_hash"], self.text(dialog, "Status"))
        self.click(dialog, "Cancel")
        self.assertEqual(self.slot()["plan"], record)
        self.click(dialog, "PrepareRemove")
        self.click(dialog, "Confirm")
        self.assertEqual(self.slot()["status"], "empty")
        self.assertIn("未写盘", self.text(dialog, "Status"))
        self.c.undo(**c.guard())
        self.assertEqual(self.slot()["plan"], record)
        self.assertEqual(untouched[-1], self.state()[-1])

    def test_late_hide_aba_project_replacement_and_stale_dependencies_never_commit_or_render(self):
        c = self.c
        request = self.displayed(mirrored=True)
        dialog = self.preview(request, "取消试录")
        untouched = self.state()

        def hide_reopen():
            dialog.hide()
            dialog.show()

        real = c._convex_line_contour_toolpath_snapshot
        name = self.line(dialog, "PlanName")

        def late_name(*args, **kw):
            result = real(*args, **kw)
            before = name.text()
            name.setText("修改后又改回")
            name.setText(before)
            return result

        with patch.object(c, "_convex_line_contour_toolpath_snapshot", side_effect=late_name):
            self.click(dialog, "PlanConfirm")
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.assertEqual(untouched, self.state())
        self.click(dialog, "PlanPrepare")

        def late_store(*args, **kw):
            result = real(*args, **kw)
            hide_reopen()
            return result

        with patch.object(c, "_convex_line_contour_toolpath_snapshot", side_effect=late_store):
            self.click(dialog, "PlanConfirm")
        self.assertEqual(untouched, self.state())
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        dialog = self.preview(request, "实际确认")
        self.click(dialog, "PlanConfirm")
        record = self.slot()["plan"]
        before = self.state()
        dialog = self.saved()
        lookup = c.inspect_project_convex_line_contour_plan

        def late_inspect(**kw):
            result = lookup(**kw)
            hide_reopen()
            return result

        with patch.object(c, "inspect_project_convex_line_contour_plan", side_effect=late_inspect):
            self.click(dialog, "Inspect")
        self.assertEqual(self.meta(dialog), "")
        self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
        self.click(dialog, "Inspect")
        compute = c._project_convex_line_contour_plan_snapshot

        def bad_summary(**kw):
            model, summary, doc, drawing = compute(**kw)
            return model, summary | {"review_hash":"f"*64}, doc, drawing

        with patch.object(c, "_project_convex_line_contour_plan_snapshot", side_effect=bad_summary):
            self.click(dialog, "Recalculate")
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog,"Status"))

        def late_compute(**kw):
            result = compute(**kw)
            hide_reopen()
            return result
        with patch.object(c, "_project_convex_line_contour_plan_snapshot", side_effect=late_compute):
            self.click(dialog, "Recalculate")
        self.blank(dialog)
        self.assertEqual(self.meta(dialog), "")
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        page = c._page_project_convex_line_contour_plan

        def drifting_page(*args):
            result = page(*args)
            result["review_hash"] = "e"*64
            return result

        with patch.object(c, "_page_project_convex_line_contour_plan", side_effect=drifting_page):
            self.combo(dialog, "Layer").setCurrentIndex(1)
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog,"Status"))
        self.assertEqual(self.meta(dialog), "")
        self.assertFalse(self.button(dialog, "PrepareRemove").isEnabled())
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")

        def late_page(*args):
            result = page(*args)
            hide_reopen()
            return result

        with patch.object(c, "_page_project_convex_line_contour_plan", side_effect=late_page):
            self.combo(dialog, "Layer").setCurrentIndex(1)
        self.blank(dialog)
        self.assertEqual(self.meta(dialog), "")
        self.click(dialog, "Inspect")
        self.click(dialog, "PrepareRemove")
        require = c._require_convex_line_plan

        def late_remove(*args, **kw):
            found = require(*args, **kw)
            hide_reopen()
            return found

        with patch.object(c, "_require_convex_line_plan", side_effect=late_remove):
            self.click(dialog, "Confirm")
        self.assertEqual(before, self.state())
        self.assertEqual(self.slot()["plan"], record)
        self.assertFalse(self.button(dialog, "Confirm").isVisible())

        key = request["edges"][2]["entity_id"]
        layer = c.get_entity(c.document.id,key)["layer"]
        for problem, action in (
            ("图层已锁定", lambda: c.update_layer(layer, locked=True, **c.guard())),
            ("角色已变化", lambda: c.set_contour_roles([mark(key, "outline")], **c.guard())),
            ("几何已变化", lambda: c.move_entities([key],[.25,.125],**c.guard())),
        ):
            action()
            dialog = self.saved()
            self.click(dialog, "Inspect")
            self.assertIn(problem, self.meta(dialog))
            self.assertIn(key, self.meta(dialog))
            self.assertIn("来源过期", self.meta(dialog))
            self.assertFalse(self.button(dialog, "Recalculate").isEnabled())
            self.assertEqual(self.tool(core._READ, self.identity(record), error=True)["code"],
                             "STALE_PROJECT_CONVEX_LINE_PLAN_SOURCE")
            self.click(dialog, "PrepareRemove")
            c.undo(**c.guard())
            self.assertFalse(self.button(dialog, "Confirm").isVisible())
            self.assertEqual(self.meta(dialog), "")
            self.blank(dialog)
        self.action(PLANAR_MENU_TITLE).trigger()
        self.assertFalse(self.window.canvas._preview)
        self.assertEqual(self.slot()["plan"], record)
        self.assertEqual(before[-1], self.state()[-1])
        path = self.folder / "切换所用工程.cad.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.file_action("另存为").trigger()
        data = path.read_bytes()
        dialog = self.saved()
        self.click(dialog, "Inspect")
        self.click(dialog, "PrepareRemove")
        previous_id = c.document.id
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.file_action("打开工程").trigger()
        self.assertNotEqual(c.document.id, previous_id)
        self.assertFalse(self.button(dialog, "Confirm").isVisible())
        self.assertFalse(self.window.canvas._preview)
        self.assertEqual(self.slot()["plan"], record)
        self.assertEqual(path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
