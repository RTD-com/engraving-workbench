"""S05 checks with geometry designed independently of customer fixtures."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPushButton

from engraving.commands import Commands
from engraving.document import Document, DrawingSource, WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.storage import read_project


def edit_row(row):
    return {key: value for key, value in row.items() if key not in ("id", "layer", "color")}


class DraftingTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()

    def created(self, name, *args, **kwargs):
        return getattr(self.c, name)(*args, **kwargs, **self.c.guard())["entity_id"]

    def entity(self, key):
        return self.c.get_entity(self.c.document.id, key)

    def group(self, name, ids, **options):
        return self.c.create_drawing_group(name, ids, **options, **self.c.guard())["group"]["id"]

    def unchanged_on_failure(self, method, code, *args, **kwargs):
        before = self.c.document.drawing, self.c.document.selection, self.c.guard()
        with self.assertRaises(WorkbenchError) as e:
            method(*args, **kwargs)
        self.assertEqual(e.exception.code, code)
        self.assertEqual((self.c.document.drawing, self.c.document.selection, self.c.guard()), before)

    def test_blank_to_mirrored_and_arrayed_drawing_survives_restart(self):
        c = self.c
        self.assertEqual(c.get_document()["entity_count"], 0)
        c.create_layer("轮廓", 4, **c.guard())
        line = self.created("create_line", (2, -3), (11, -3))
        hole = self.created("create_circle", (7, 5), 3, layer="轮廓")
        arc = self.created("create_arc", (15, 10), (10, 15), (5, 10))
        start, end = (-10, 0), (7, 2)
        c.create_spline([start, (-4, 4), (1, -1), end], **c.guard())
        spline = c.document.selection[0]
        bulge = 2**0.5 - 1
        board = self.created("create_polyline", [(2, 0, bulge), (12, 0), (12, 6), (2, 6)], True,
                             layer="轮廓")
        self.assertEqual(c.get_document()["entity_counts"], {"LINE": 1, "CIRCLE": 1, "ARC": 1, "POLYLINE": 2})
        points = self.entity(spline)["vertices"]
        self.assertGreater(len(points), 4)
        self.assertEqual((points[0][:2], points[-1][:2]), (list(start), list(end)))
        self.assertTrue(all(v[2] == 0 for v in points))
        self.assertEqual(self.entity(arc)["center"], [10, 10])
        self.assertEqual(self.entity(arc)["radius"], 5)
        c.edit_entity_geometry(line, {"type": "LINE", "start": [2, -4], "end": [13, -4]},
                               preview=False, **c.guard())
        group = self.group("一组异形", [arc, board])
        c.select_drawing_group(group, **c.guard())
        self.assertEqual(c.document.selection, (arc, board))
        c.mirror_entities(list(c.document.selection), [0, 0], [1, 0], **c.guard())
        self.assertEqual(self.entity(arc)["center"], [10, -10])
        # The top half is now the bottom half but stays a true CCW ARC.
        self.assertEqual(self.entity(arc)["start_angle"], 180)
        self.assertEqual(self.entity(arc)["end_angle"], 360)
        self.assertEqual(self.entity(board)["vertices"][0], [2, 0, -bulge])
        self.assertTrue(self.entity(board)["closed"])
        self.assertEqual(self.entity(board)["layer"], "轮廓")
        self.assertEqual(c.get_drawing_group(group, **c.guard())["entity_ids"], [arc, board])
        before_array = c.document.drawing
        clones = c.array_rectangular([hole], 2, 2, 23, 29, **c.guard())["entity_ids"]
        self.assertEqual([self.entity(i)["center"] for i in clones], [[30, 5], [7, 34], [30, 34]])
        self.assertEqual(len({hole, *clones}), 4)
        final = c.document.drawing
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before_array)
        c.redo(**c.guard())
        self.assertEqual(c.document.drawing, final)
        with TemporaryDirectory() as root:
            path = Path(root) / "drafting.cad.json"
            c.call_local("save_project_as", {"path": path.name, **c.guard()}, path.parent)
            disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(disk["schema_version"], 4)
            self.assertEqual(read_project(path), final)
            c.call_local("open_project", {"path": path.name, **c.guard()}, path.parent)
            self.assertEqual(c.document.drawing, final)
            self.assertEqual(c.get_drawing_group(group, **c.guard())["entity_ids"], [arc, board])
            self.assertEqual(self.entity(line)["end"], [13, -4])
            self.assertFalse(c.document.dirty)

    def test_live_numeric_replacement_of_all_types_preserves_ids_and_no_op_history(self):
        c = self.c
        keys = (
            self.created("create_line", (0, 0), (9, 0)),
            self.created("create_circle", (20, 0), 4),
            self.created("create_arc", (5, 0), (0, 5), (-5, 0)),
            self.created("create_polyline", [(0, -10), (6, -10), (4, -5)]),
        )
        cases = (
            {"type": "LINE", "start": [0, 0], "end": [3, 4]},
            {"type": "CIRCLE", "center": [18, 0], "radius": 2.5},
            {"type": "ARC", "center": [-7, 4], "radius": 6, "start_angle": 350, "end_angle": 10},
            {"type": "POLYLINE", "vertices": [[0, -10, 0.5], [6, -10, 0], [4, -5, -0.25]], "closed": True},
        )
        c.set_entity_style([keys[0]], color=3, **c.guard())
        group = self.group("保持形状 ID", list(keys))
        for key, shape in zip(keys, cases, strict=True):
            with self.subTest(kind=shape["type"]):
                before = c.document.drawing, c.guard(), c.document.selection
                preview = c.edit_entity_geometry(key, shape, **c.guard())
                self.assertEqual(preview["preview"], [shape])
                self.assertEqual((c.document.drawing, c.guard(), c.document.selection), before)
                c.edit_entity_geometry(key, shape, preview=False, **c.guard())
                self.assertEqual(edit_row(self.entity(key)), shape)
                self.assertEqual(c.document.revision, before[1]["expected_revision"] + 1)
                self.assertEqual(c.get_drawing_group(group, **c.guard())["entity_ids"], list(keys))
                snapshot = c.guard()
                c.edit_entity_geometry(key, shape, preview=False, **snapshot)
                self.assertEqual(c.guard(), snapshot)
        self.assertEqual(self.entity(keys[0])["color"], 3)
        self.assertEqual(c.measure_bounds(c.document.id, [keys[0]])["bounds"]["width"], 3)
        arc_bounds = c.measure_bounds(c.document.id, [keys[2]])["bounds"]
        self.assertAlmostEqual(arc_bounds["max_x"], -1)
        self.assertAlmostEqual(arc_bounds["height"], 2.083778132, places=8)

    def test_invalid_and_stale_numeric_edits_do_not_mutate(self):
        c = self.c
        line = self.created("create_line", (1, 1), (9, 1))
        circle = self.created("create_circle", (10, 0), 2)
        arc = self.created("create_arc", (5, 0), (0, 5), (-5, 0))
        poly = self.created("create_polyline", [(0, 0), (6, 0), (3, 5)])
        l, ci, a, p = map(lambda key: edit_row(self.entity(key)), (line, circle, arc, poly))
        cases = (
            (line, l | {"end": [1, 1]}), (line, l | {"end": [True, 1]}),
            (line, l | {"end": [float("nan"), 1]}), (line, l | {"layer": "0"}),
            (line, ci), (circle, ci | {"radius": -1}), (circle, ci | {"center": [1e18, -1e18]}),
            (arc, a | {"end_angle": a["start_angle"]}), (arc, a | {"end_angle": a["start_angle"] + 361}),
            (poly, p | {"vertices": [[0, 0], [2, 0], [0, 0]], "closed": True}),
            (poly, p | {"vertices": [[0, 0], [2, 0]], "closed": True}),
            (poly, p | {"vertices": [[0, 0, 1e-20], [2, 0], [1, 1]], "closed": True}),
        )
        for key, shape in cases:
            for preview in (False, True):
                with self.subTest(shape=shape, preview=preview):
                    self.unchanged_on_failure(c.edit_entity_geometry, "INVALID_ARGUMENT", key, shape,
                                              preview=preview, **c.guard())
        old = c.guard()
        c.create_layer("备用", 8, **c.guard())
        self.unchanged_on_failure(c.edit_entity_geometry, "STALE_DOCUMENT", line, l, preview=False, **old)
        c.set_entity_style([line], layer="备用", **c.guard())
        c.update_layer("备用", locked=True, **c.guard())
        self.unchanged_on_failure(c.edit_entity_geometry, "LAYER_NOT_EDITABLE", line, l, preview=False, **c.guard())
        # Two semicircles are a real closed path, not a degenerate line out and back.
        c.edit_entity_geometry(poly, p | {"vertices": [[0, 0, 1], [2, 0, 1]], "closed": True},
                               preview=False, **c.guard())
        self.assertEqual(c.measure_bounds(c.document.id, [poly])["bounds"]["height"], 2)

    def test_nested_group_selection_and_dissolve_with_undo_redo(self):
        c = self.c
        c.create_layer("内屉", 6, **c.guard())
        a = self.created("create_line", (0, 0), (4, 0))
        b = self.created("create_circle", (11, -5), 2, layer="内屉")
        d = self.created("create_circle", (12, 7), 3)
        spare = self.created("create_line", (0, -5), (4, -5))
        outer = self.group("同名", [a])
        middle = self.group("同名", [b], parent_id=outer)
        inner = self.group("小组", [d], parent_id=middle)
        one = c.list_drawing_groups(offset=1, limit=1, **c.guard())
        self.assertEqual((one["total"], one["next_offset"], one["groups"][0]["id"]), (3, 2, middle))
        c.update_layer("内屉", off=True, **c.guard())
        state = c.guard()
        result = c.select_drawing_group(outer, **state)
        self.assertEqual((result["selected_count"], result["hidden_count"]), (2, 1))
        self.assertEqual(c.document.selection, (a, d))
        self.assertEqual(c.guard(), state)
        self.unchanged_on_failure(c.ungroup_drawing_group, "LAYER_NOT_EDITABLE", middle, **c.guard())
        c.update_layer("内屉", off=False, **c.guard())
        c.rename_drawing_group(inner, "更新名称", **c.guard())
        state = c.guard()
        self.assertFalse(c.rename_drawing_group(inner, "更新名称", **state)["changed"])
        self.assertEqual(c.guard(), state)
        before = c.document.drawing
        result = c.ungroup_drawing_group(middle, **c.guard())
        self.assertEqual((result["released_count"], result["promoted_group_ids"]), (1, [inner]))
        self.assertEqual(c.get_drawing_group(inner, **c.guard())["group"]["parent_id"], outer)
        self.assertEqual(c.document.drawing.entities, before.entities)
        after = c.document.drawing
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before)
        c.redo(**c.guard())
        self.assertEqual(c.document.drawing, after)
        self.assertEqual(c.select_drawing_group(inner, **c.guard())["selected_count"], 1)
        self.assertEqual(c.document.selection, (d,))
        self.assertIn(spare, [row.id for row in c.document.drawing.entities])
        self.group("可再次成组", [b])

    def test_group_bad_reference_and_batch_rejection_preserves_original(self):
        c = self.c
        a = self.created("create_line", (0, 0), (4, 0))
        b = self.created("create_circle", (11, -5), 2)
        first = self.group("已有", [a])
        for ids, parent, code in (([a, b], None, "ALREADY_GROUPED"), ([b, b], None, "INVALID_ARGUMENT"),
                                  ([b], "missing", "UNKNOWN_GROUP"), ([], None, "INVALID_ARGUMENT"),
                                  ([b, "not-an-entity"], None, "UNKNOWN_ENTITY")):
            with self.subTest(ids=ids, parent=parent):
                self.unchanged_on_failure(c.create_drawing_group, code, "新组", ids,
                                          parent_id=parent, **c.guard())
        self.unchanged_on_failure(c.create_drawing_group, "INVALID_PROJECT_METADATA", "\n", [b], **c.guard())
        self.unchanged_on_failure(c.rename_drawing_group, "INVALID_PROJECT_METADATA", first, "\0", **c.guard())
        self.unchanged_on_failure(c.get_drawing_group, "INVALID_ARGUMENT", first, limit=True, **c.guard())
        self.assertEqual(c.get_drawing_group(first, offset=2**100, **c.guard())["entity_ids"], [])
        old = c.guard()
        self.group("独立组", [b])
        self.unchanged_on_failure(c.ungroup_drawing_group, "STALE_DOCUMENT", first, **old)

    def test_group_and_source_survive_edit_and_join_prunes_only_removed_member(self):
        c = self.c
        a = self.created("create_line", (0, 0), (4, 0))
        b = self.created("create_line", (4, 0), (10, 0))
        c.document = Document(replace(c.document.drawing, sources=(
            DrawingSource("src", "synthetic", "cm", "explicit", (10, 0, 0, 0, 10, 0), (a, b)),
        )))
        group = self.group("同轮廓", [a, b])
        c.edit_entity_geometry(b, {"type": "LINE", "start": [4, 0], "end": [11, 0]},
                               preview=False, **c.guard())
        before = c.document.drawing
        self.assertEqual(before.sources[0].entity_ids, (a, b))
        joined = c.join_contours([a, b], **c.guard())
        self.assertEqual(joined["entity_ids"], [a])
        self.assertEqual(c.get_drawing_group(group, **c.guard())["entity_ids"], [a])
        self.assertEqual(c.document.drawing.sources[0].entity_ids, (a,))
        self.assertEqual(c.document.drawing.sources[0].to_project_mm, before.sources[0].to_project_mm)
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before)

    def test_geometry_edit_not_group_metadata_marks_existing_operations_stale(self):
        c = self.c
        circle = self.created("create_circle", [0, 0], 5)
        spec = {"mode": "closed_profile", "compensation": "none", "tool_diameter_mm": 2,
                "depth_mm": 2, "max_stepdown_mm": 1, "safety_z_mm": 5, "stock_bounds_mm": [-8, -8, 8, 8]}
        result = c.cam_preview([circle], spec, **c.guard())
        op = c.cam_commit([circle], spec, **c.guard(), plan_hash=result["plan_hash"], request_id="offline")["operation_id"]
        self.group("外轮廓", [circle])
        self.assertFalse(c.cam_get(c.document.id, op)["stale"])
        c.edit_entity_geometry(circle, {"type": "CIRCLE", "center": [0, 0], "radius": 4.75},
                               preview=False, **c.guard())
        self.assertTrue(c.cam_get(c.document.id, op)["stale"])
        c.undo(**c.guard())
        self.assertFalse(c.cam_get(c.document.id, op)["stale"])

    def test_strict_mcp_dispatch_preview_and_group_roundtrip(self):
        c = self.c
        line = self.created("create_line", (0, 0), (6, 0))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            server = make_server(root)
            attempted = []

            def local(ws, name, args):
                attempted.append(name)
                try:
                    return {"ok": True, "result": c.call_local(name, args, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def call(tool, **arguments):
                return (await server.call_tool(tool, arguments)).structured_content["result"]

            async def check():
                tools = {row.name: row for row in await server.list_tools()}
                self.assertFalse(tools["edit_entity_geometry"].input_schema["additionalProperties"])
                old = c.guard()
                replacement = {"type": "LINE", "start": [0, 0], "end": [8, 1]}
                result = await call("edit_entity_geometry", entity_id=line, geometry=replacement, **old)
                self.assertEqual(result["preview"], [replacement])
                self.assertEqual(c.guard(), old)
                for bad in (replacement | {"unknown": 2}, replacement | {"end": [True, 1]},
                            {"type": "ARC", "center": [0, 0], "radius": 3}):
                    before = list(attempted)
                    with self.assertRaises(ToolError):
                        await call("edit_entity_geometry", entity_id=line, geometry=bad, preview=False, **old)
                    self.assertEqual(attempted, before)
                await call("edit_entity_geometry", entity_id=line, geometry=replacement, preview=False, **old)
                box = (await call("create_drawing_group", name="通过命令成组", entity_ids=[line], **c.guard()))["group"]
                listed = await call("list_drawing_groups", **c.guard())
                self.assertEqual(listed["groups"], [box])
                direct = await call("get_drawing_group", group_id=box["id"], **c.guard())
                self.assertEqual(direct["entity_ids"], [line])
                await call("rename_drawing_group", group_id=box["id"], name="已改名", **c.guard())
                await call("select_drawing_group", group_id=box["id"], **c.guard())
                self.assertEqual(c.document.selection, (line,))
                await call("ungroup_drawing_group", group_id=box["id"], **c.guard())
                self.assertEqual(c.document.drawing.groups, ())
                self.assertEqual(self.entity(line)["end"], [8, 1])
            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(check())


class DesktopDraftingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from engraving.desktop import WorkbenchWindow

        cls.Window = WorkbenchWindow
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.window = self.Window(Path(folder))
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, text):
        next(action for action in self.window.actions() if action.text() == text).trigger()
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        return dialog

    @staticmethod
    def confirm(dialog):
        return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)

    def test_numeric_form_prefills_real_values_cancel_and_confirm_use_shared_command(self):
        a = self.c.create_circle([2.125, -3.5], 3.25, **self.c.guard())["entity_id"]
        dlg = self.action("数值编辑对象…")
        self.assertEqual([box.text() for box in dlg.findChildren(QLineEdit)], ["2.125", "-3.5", "3.25"])
        radius = next(box for box in dlg.findChildren(QLineEdit) if box.accessibleName() == "半径 (mm)")
        radius.setText("5.125")
        before = self.c.guard()
        preview = dlg.findChild(QPushButton, "commandPreview")
        with patch.object(self.c, "edit_entity_geometry", wraps=self.c.edit_entity_geometry) as shared:
            preview.click()
            self.assertTrue(self.window.canvas._preview)
            self.assertEqual(shared.call_args.kwargs["preview"], True)
        self.assertEqual(self.c.guard(), before)
        dlg.reject()
        self.assertFalse(self.window.canvas._preview)
        self.assertEqual(self.c.get_entity(self.c.document.id, a)["radius"], 3.25)
        dlg = self.action("数值编辑对象…")
        next(box for box in dlg.findChildren(QLineEdit) if box.accessibleName() == "半径 (mm)").setText("4.75")
        self.confirm(dlg).click()
        self.assertEqual(self.c.get_entity(self.c.document.id, a)["radius"], 4.75)

    def test_group_menus_select_rename_and_ungroup_explicit_group(self):
        c = self.c
        ids = [c.create_circle([18, 3], 2, **c.guard())["entity_id"],
               c.create_line([0, 0], [12, 3], **c.guard())["entity_id"]]
        c.select_entities(ids)
        dlg = self.action("将选区成组…")
        dlg.findChild(QLineEdit).setText("手工组")
        self.confirm(dlg).click()
        group, = c.document.drawing.groups
        self.assertEqual(group.entity_ids, tuple(ids))
        c.select_entities([])
        dlg = self.action("选择分组…")
        self.assertEqual(dlg.findChild(QComboBox).currentData(), group.id)
        self.confirm(dlg).click()
        self.assertEqual(c.document.selection, tuple(ids))
        dlg = self.action("重命名分组…")
        dlg.findChild(QLineEdit).setText("手工组改名")
        self.confirm(dlg).click()
        self.assertEqual(c.document.drawing.groups[0].name, "手工组改名")
        before = c.document.drawing
        dlg = self.action("解散分组…")
        dlg.reject()
        self.assertIs(c.document.drawing, before)
        dlg = self.action("解散分组…")
        self.confirm(dlg).click()
        self.assertEqual(c.document.drawing.groups, ())
        self.assertEqual(c.document.drawing.entities, before.entities)

    def test_numeric_and_group_forms_reject_old_selection_or_document(self):
        c = self.c
        a = c.create_circle([0, 0], 2, **c.guard())["entity_id"]
        b = c.create_circle([6, 6], 3, **c.guard())["entity_id"]
        c.select_entities([a])
        dlg = self.action("数值编辑对象…")
        dlg.findChild(QPushButton, "commandPreview").click()
        self.assertTrue(self.window.canvas._preview)
        c.select_entities([b])
        c.select_entities([a])
        self.assertFalse(self.window.canvas._preview)
        self.assertFalse(self.confirm(dlg).isEnabled())
        self.assertIn("已变化", dlg.findChild(QLabel, "error").text())
        dlg.reject()

        dlg = self.action("将选区成组…")
        start = c.guard()
        c.create_layer("其他图层", 3, **c.guard())
        self.assertFalse(self.confirm(dlg).isEnabled())
        dlg.findChild(QDialogButtonBox).accepted.emit()
        self.assertEqual(c.document.drawing.groups, ())
        self.assertEqual(c.document.revision, start["expected_revision"] + 1)
