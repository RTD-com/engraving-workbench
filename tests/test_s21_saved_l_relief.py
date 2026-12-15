"""S21 typed L recipe: real registered tools, native project round trip and old consumer isolation."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QListWidget, QPushButton

from engraving import storage
from engraving.document import LReliefOperation, ReliefOperation, WorkbenchError
import test_s18_r12_l_perimeter_two_pair as authored
import test_s18_r12_l_recipe_pair as registered
from test_s19_relief_l_boundary import _NX, _VALUES, box_for, heights
from test_s20_relief_l_process import spec
import test_s20_relief_desktop as qt
from test_s21_cam_state import attached

_L_KIND = "relief_process_l_boundary"
_PREVIEW = "preview_relief_process_l_boundary"
_COMMIT = "cam_commit_relief_process_l_boundary"
_READ = "cam_read_relief_process_l_boundary"
_REFRESH = "cam_refresh_relief_process_l_boundary_preview"
_APPLY = "cam_refresh_relief_process_l_boundary_commit"
_FAR = (-621_918.25, 508_203.375)


class S21SavedLReliefTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    imported = authored.S18R12LPerimeterTwoPairTests.imported

    def state(self):
        c, doc = self.c, self.c.document
        return (c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, doc._index,
                tuple(doc._history), {path.name: path.read_bytes() for path in self.workspace.iterdir()})

    def install(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))

    def row(self, oid):
        return self.c.cam_get(self.c.document.id, oid)

    def opts(self, oid, **fields):
        return {"operation_id": oid, **self.c.guard(), **fields}

    def refuses(self, tool, args, code):
        before = self.state()
        result = self.tool(tool, args, error=True)
        self.assertEqual(result["code"], code, result)
        self.assertEqual(self.state(), before)

    def create(self, grid_id, settings, corner, key):
        args = {"grid_id": grid_id, "spec": settings, "corner_cutout_work_mm": corner, **self.c.guard()}
        preview = self.tool(_PREVIEW, args | {"limit": 1})
        commit = args | {"plan_hash": preview["plan_hash"], "request_id": key}
        result = self.tool(_COMMIT, commit)
        self.assertFalse(result["replayed"])
        return result["operation_id"], commit

    def write_project(self, name):
        self.tool("save_project_as", self.c.guard() | {"path": name})
        return self.workspace / name

    def test_mixed_order_v12_with_v11_dormant_recipe_real_save_as_and_new_identity(self):
        c = self.c
        request, _, _ = self.imported()
        near, far = heights(), replace(heights(anchor=_FAR), id="different-grid")
        self.install(near, far)
        trace = c.create_line((2, 11), (8, 14), **c.guard())["entity_id"]
        planar = attached(c, trace, "ordinary-planar-line")
        old_rect = {"grid_id": near.id, "spec": spec(), **c.guard()}
        rectangular = self.tool("preview_relief_process", old_rect | {"limit": 1})
        rect_id = self.tool("cam_commit_relief_process", old_rect | {
            "request_id": "ordinary-rectangle", "plan_hash": rectangular["plan_hash"]})["operation_id"]
        v10_path = self.write_project("legacy-terrain.cad.json")
        initial_v10 = v10_path.read_bytes()
        self.assertEqual(json.loads(initial_v10)["schema_version"], 10)
        request |= c.guard()
        handoff = self.tool("prepare_engraving_recipe_pair", request)["handoff"]
        preset = self.tool("capture_engraving_recipe_pair_preset", {"handoff": handoff, **c.guard()})["preset"]
        draft = self.tool("store_project_recipe_pair_draft", {"name": "独立配方合成", "handoff": handoff,
                                                             "preset_hash": preset["preset_hash"], **c.guard()})["draft"]
        v11_path = self.write_project("legacy-with-pair.cad.json")
        initial_v11 = v11_path.read_bytes()
        self.assertEqual(json.loads(initial_v11)["schema_version"], 11)

        first, save_args = self.create(near.id, spec(), box_for(False, False), "first-L-review")
        self.assertEqual(self.tool(_COMMIT, save_args)["operation_id"], first)
        second, _ = self.create(far.id, spec(_FAR), box_for(True, False), "second-L-review")
        self.assertEqual(initial_v11, v11_path.read_bytes())
        self.assertEqual(initial_v10, v10_path.read_bytes())
        c.select_entities([trace])
        target = [second, planar, first, rect_id]
        self.tool("cam_reorder", {"operation_ids": target, **c.guard()})
        state = self.state()
        self.assertEqual(c.document.selection, (trace,))
        rows = self.tool("cam_list", {"document_id": c.document.id})["operations"]
        self.assertEqual([r["operation_id"] for r in rows], target)
        self.assertEqual([r["kind"] for r in rows], [_L_KIND, "planar", _L_KIND, "relief_process"])
        pages = {}
        for oid, grid_id, settings, corner in ((first, near.id, spec(), box_for(False, False)),
                                              (second, far.id, spec(_FAR), box_for(True, False))):
            saved = self.tool(_READ, self.opts(oid, limit=3))
            self.assertEqual(saved, c.cam_read_relief_process_l_boundary(**self.opts(oid, limit=3)))
            expected = self.tool(_PREVIEW, {"grid_id": grid_id, "spec": settings, "corner_cutout_work_mm": corner,
                                            "limit": 3, **c.guard()})
            self.assertEqual(saved["preview_plan_hash"], expected["plan_hash"])
            self.assertNotEqual(saved["plan_hash"], expected["plan_hash"])
            self.assertEqual(saved["scope"], "offline_saved_relief_l_boundary_process_preview")
            self.assertEqual(saved["boundary_id"], expected["boundary_id"])
            self.assertEqual(saved["source_plan_hash"], expected["source_plan_hash"])
            self.assertEqual(saved["setup"]["corner_cutout_work_mm"], corner)
            self.assertEqual(saved["steps"], expected["steps"])
            self.assertTrue(saved["both_outer_arms_scanned"])
            self.assertFalse(saved["physical_verified"] or saved["machine_ready"] or saved["coverage_verified"])
            self.assertIsNone(self.row(oid)["preview"])
            self.assertEqual(self.row(oid)["corner_cutout_work_mm"], corner)
            for hash_value in (None, expected["plan_hash"]):
                self.refuses(_READ, self.opts(oid, offset=3, plan_hash=hash_value), "PREVIEW_MISMATCH")
            pages[oid] = saved
        self.assertEqual(self.state(), state)
        self.refuses(_READ, self.opts(first, offset=3, plan_hash=pages[second]["plan_hash"]), "PREVIEW_MISMATCH")
        self.refuses("cam_read_relief_process", self.opts(first), "UNSUPPORTED_OPERATION_TYPE")
        self.refuses("cam_refresh_relief_process_preview", self.opts(first), "UNSUPPORTED_OPERATION_TYPE")
        self.refuses("cam_refresh_relief_process_commit", self.opts(first, refresh_hash=pages[first]["plan_hash"]),
                     "UNSUPPORTED_OPERATION_TYPE")
        for oid in (rect_id, planar):
            self.refuses(_READ, self.opts(oid), "UNSUPPORTED_OPERATION_TYPE")
            self.refuses(_REFRESH, self.opts(oid), "UNSUPPORTED_OPERATION_TYPE")
        self.refuses("inspect_toolpath_model", self.c.guard() | {"operation_ids": [planar, first]}, "UNSUPPORTED_OPERATION_TYPE")
        self.refuses("inspect_relief_playback", self.opts(first, spec={"sample_spacing_mm": [1., 1.]}), "UNSUPPORTED_OPERATION_TYPE")
        self.refuses("inspect_eng_write_preflight", self.c.guard() | {"operation_ids": [planar, first]},
                     "UNSUPPORTED_OPERATION_TYPE")
        self.assertIn("UNSUPPORTED_OPERATION_TYPE", c.cam_check_setup(**c.guard())["blocker_codes"])
        rect_page = self.tool("cam_read_relief_process", self.opts(rect_id, limit=1))
        self.assertEqual(rect_page["scope"], "offline_saved_relief_process_preview")
        rect_preview = self.tool("preview_relief_process", old_rect | c.guard() | {"limit": 1})
        self.refuses("cam_commit_relief_process", old_rect | c.guard() | {
                     "request_id": save_args["request_id"], "plan_hash": rect_preview["plan_hash"]}, "REQUEST_CONFLICT")
        self.refuses(_COMMIT, save_args | c.guard() | {"request_id": "ordinary-rectangle"}, "REQUEST_CONFLICT")
        self.refuses(_COMMIT, save_args | c.guard() | {"corner_cutout_work_mm": box_for(True, False)}, "REQUEST_CONFLICT")
        self.refuses(_COMMIT, save_args | c.guard() | {"request_id": "cannot-mix-preview",
                     "plan_hash": rect_preview["plan_hash"]}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_READ, self.opts(first, path="not-an-output.eng"))
        with self.assertRaises(ToolError):
            self.tool(_REFRESH, self.opts(first, corner_cutout_work_mm=box_for(True, False)))

        c.cam_set_enabled(second, False, **c.guard())
        self.assertFalse(self.row(second)["enabled"])
        c.undo(**c.guard())
        self.assertTrue(self.row(second)["enabled"])
        c.redo(**c.guard())
        self.assertFalse(self.row(second)["enabled"])
        path = self.write_project("typed-mixed.cad.json")
        disk = json.loads(path.read_bytes())
        self.assertEqual(disk["schema_version"], 12)
        self.assertEqual(disk["recipe_pair_draft"], draft)
        self.assertEqual([r["id"] for r in disk["cam_operations"]], target)
        for entry in (disk["cam_operations"][0], disk["cam_operations"][2]):
            self.assertEqual(set(entry), {"id", "request_id", "plan_hash", "source_hash", "parameters", "enabled",
                                         "dependency_hash", "kind", "grid_id", "request_hash", "corner_cutout_work_mm"})
            self.assertEqual(entry["kind"], _L_KIND)
        old = self.opts(first, plan_hash=pages[first]["plan_hash"], offset=3)
        self.tool("open_project", c.guard() | {"path": path.name})
        self.assertIs(type(c.document.drawing.cam_operations[0]), LReliefOperation)
        self.assertIs(type(c.document.drawing.cam_operations[-1]), ReliefOperation)
        self.assertEqual(self.tool("inspect_project_recipe_pair_draft", c.guard())["draft"], draft)
        self.refuses(_READ, old, "STALE_DOCUMENT")
        self.refuses(_READ, old | c.guard(), "PREVIEW_MISMATCH")
        self.refuses(_READ, self.opts(second), "DISABLED_OPERATION")
        current = self.tool(_READ, self.opts(first, limit=3))
        self.assertEqual(current["steps"], pages[first]["steps"])
        self.assertNotEqual(current["plan_hash"], pages[first]["plan_hash"])
        for oid in (first, second):
            c.cam_delete(oid, **c.guard())
        downgraded = self.write_project("without-L.cad.json")
        self.assertEqual(json.loads(downgraded.read_bytes())["schema_version"], 11)
        self.assertEqual(json.loads(downgraded.read_bytes())["recipe_pair_draft"], draft)

    def test_checked_refresh_requires_same_declared_recipe_and_current_enabled_real_source(self):
        c = self.c
        near, other = heights(), replace(heights(anchor=_FAR), id="non-reference")
        self.install(near, other)
        oid, create = self.create(near.id, spec(), box_for(False, False), "only-l")
        start = self.tool(_READ, self.opts(oid, limit=3))
        self.install(replace(near, name="重命名测试网格"), replace(other, name="非引用名称"))
        self.assertFalse(self.row(oid)["stale"])
        self.refuses(_READ, self.opts(oid, plan_hash=start["plan_hash"], offset=3), "PREVIEW_MISMATCH")
        change = list(_VALUES)
        change[7*_NX+1] += .25
        self.install(heights(values=change), other)
        self.assertEqual(self.row(oid)["stale_reasons"], ["OPERATION_GRID_CHANGED"])
        self.refuses(_READ, self.opts(oid), "STALE_OPERATION")
        c.cam_set_enabled(oid, False, **c.guard())
        with patch.object(c, "_relief_process_l_snapshot", side_effect=AssertionError("disabled should not solve")):
            self.refuses(_READ, self.opts(oid), "DISABLED_OPERATION")
            self.refuses(_REFRESH, self.opts(oid), "DISABLED_OPERATION")
        c.cam_set_enabled(oid, True, **c.guard())
        self.refuses(_READ, self.opts(oid), "STALE_OPERATION")
        self.assertTrue(self.tool(_COMMIT, create)["replayed"])
        self.assertTrue(self.row(oid)["stale"])
        old = self.opts(oid)
        before = self.state()
        trial = self.tool(_REFRESH, old)
        self.assertTrue(trial["would_change"])
        self.assertEqual(self.state(), before)
        self.assertEqual(trial["preview"]["setup"]["corner_cutout_work_mm"], box_for(False, False))
        expected = self.tool(_PREVIEW, {k: v for k, v in create.items()
                                       if k in {"grid_id", "spec", "corner_cutout_work_mm"}} | c.guard())
        self.assertEqual(trial["preview"], expected)
        self.refuses(_APPLY, self.opts(oid, refresh_hash=expected["plan_hash"]), "PREVIEW_MISMATCH")
        c.create_line((5, 17), (7, 19), **c.guard())
        self.refuses(_APPLY, old | {"refresh_hash": trial["refresh_hash"]}, "STALE_DOCUMENT")
        self.refuses(_APPLY, self.opts(oid, refresh_hash=trial["refresh_hash"]), "PREVIEW_MISMATCH")
        fresh = self.tool(_REFRESH, self.opts(oid))
        self.assertTrue(self.tool(_APPLY, self.opts(oid, refresh_hash=fresh["refresh_hash"]))["changed"])
        self.assertFalse(self.row(oid)["stale"])
        self.assertEqual(self.tool(_READ, self.opts(oid))["steps"], fresh["preview"]["steps"])
        self.assertEqual(c.document.drawing.cam_operations[0].plan_hash, create["plan_hash"])
        c.undo(**c.guard())
        self.assertTrue(self.row(oid)["stale"])
        c.redo(**c.guard())
        self.assertFalse(self.row(oid)["stale"])
        same = self.tool(_REFRESH, self.opts(oid))
        self.assertFalse(same["would_change"])
        state = self.state()
        self.assertFalse(self.tool(_APPLY, self.opts(oid, refresh_hash=same["refresh_hash"]))["changed"])
        self.assertEqual(self.state(), state)
        self.install(other)
        self.assertEqual(self.row(oid)["stale_reasons"], ["MISSING_OPERATION_GRID"])
        self.refuses(_READ, self.opts(oid), "MISSING_OPERATION_GRID")
        self.refuses(_REFRESH, self.opts(oid), "MISSING_OPERATION_GRID")
        missing = self.write_project("missing-but-auditable.cad.json")
        self.tool("open_project", c.guard() | {"path": missing.name})
        self.refuses(_READ, self.opts(oid), "MISSING_OPERATION_GRID")
        change[7*_NX+1] = 18.
        self.install(heights(values=change), other)
        self.refuses(_REFRESH, self.opts(oid), "RELIEF_FINISHING_Z_RANGE")
        self.refuses(_APPLY, self.opts(oid, refresh_hash=same["refresh_hash"]), "RELIEF_FINISHING_Z_RANGE")

    def test_archive_strictness_dependency_tamper_and_late_preview_do_not_change_project(self):
        c = self.c
        self.install(heights())
        oid, create = self.create("l-domain", spec(), box_for(False, False), "typed-cutout")
        saved = self.write_project("healthy.cad.json")
        healthy = json.loads(saved.read_bytes())
        self.assertNotIn("recipe_pair_draft", healthy)
        row, = healthy["cam_operations"]
        stripped = {k: v for k, v in row.items() if k != "corner_cutout_work_mm"}
        for i, bad in enumerate((
                healthy | {"schema_version": 11},
                healthy | {"cam_operations": []},
                healthy | {"cam_operations": [row | {"steps": []}]},
                healthy | {"cam_operations": [row | {"kind": "relief_process"}]},
                healthy | {"cam_operations": [stripped]},
                healthy | {"cam_operations": [row | {"corner_cutout_work_mm": [1, 2, 3, 4]}]},
                healthy | {"recipe_pair_draft": None},
                json.dumps(healthy | {"cam_operations": [row | {"corner_cutout_work_mm": [
                    "NONZERO_UNDERFLOW", *row["corner_cutout_work_mm"][1:]]}]}).replace('"NONZERO_UNDERFLOW"', "1e-999"),
        )):
            invalid = self.workspace / f"damaged-{i}.cad.json"
            invalid.write_text(bad if isinstance(bad, str) else json.dumps(bad), "utf-8")
            before = self.state()
            with self.assertRaises(WorkbenchError) as blocked:
                storage.read_project(invalid)
            self.assertEqual(blocked.exception.code, "INVALID_FILE")
            self.refuses("open_project", c.guard() | {"path": invalid.name}, "INVALID_FILE")
            self.assertEqual(self.state(), before)
        tampered = self.workspace / "different-valid-corner.cad.json"
        tampered.write_text(json.dumps(healthy | {"cam_operations": [row | {
            "corner_cutout_work_mm": box_for(True, False)}]}), "utf-8")
        self.tool("open_project", c.guard() | {"path": tampered.name})
        self.assertEqual(self.row(oid)["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.refuses(_READ, self.opts(oid), "STALE_OPERATION")
        self.refuses(_REFRESH, self.opts(oid), "OPERATION_DEPENDENCIES_CHANGED")
        self.tool("open_project", c.guard() | {"path": saved.name})
        # Merely making an S20 preview is not authorization to save a bad source/plan.
        next_request = create | c.guard() | {"request_id": "second-try"}
        fresh = self.tool(_PREVIEW, {k:v for k,v in next_request.items() if k not in {"plan_hash", "request_id"}})
        next_request["plan_hash"] = fresh["plan_hash"]
        frozen = c._relief_process_l_snapshot("l-domain", spec(), box_for(False, False), **c.guard())
        with patch.object(c, "_relief_process_l_snapshot", return_value=replace(frozen, steps=frozen.steps[:-1])):
            self.refuses(_COMMIT, next_request, "PREVIEW_MISMATCH")
        with patch.object(c, "_relief_process_l_snapshot", return_value=replace(frozen, plan_hash="f" * 64)):
            self.refuses(_READ, self.opts(oid), "PREVIEW_MISMATCH")


class S21LRecipeExistingDesktopTests(unittest.TestCase):
    setUpClass = classmethod(qt.S20ReliefDesktopTests.setUpClass.__func__)
    setUp = qt.S20ReliefDesktopTests.setUp
    close_window = qt.S20ReliefDesktopTests.close_window
    install = qt.S20ReliefDesktopTests.install
    action = qt.S20ReliefDesktopTests.action

    def test_existing_list_and_opt_in_enable_do_not_route_l_recipe_to_rectangle_desktop(self):
        c, grid = self.c, heights()
        self.install(grid)
        a = c.create_line((1, 12), (7, 15), **c.guard())["entity_id"]
        planar = attached(c, a, "other-shape")
        args = (grid.id, spec(), box_for(False, False))
        peek = c.preview_relief_process_l_boundary(*args, **c.guard(), limit=1)
        oid = c.cam_commit_relief_process_l_boundary(*args, **c.guard(), plan_hash=peek["plan_hash"],
                                                      request_id="existing-window")["operation_id"]

        def choose(_parent, _title, _caption, choices, *, editable):
            self.assertFalse(editable)
            picked = next(text for text in choices if oid[:8] in text)
            self.assertIn("L 形浮雕粗精配方", picked)
            return picked, True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=choose),
              patch("engraving.desktop.open_saved_relief_process", side_effect=AssertionError("wrong saved window")),
              patch("engraving.desktop.open_saved_l_relief_process") as open_typed):
            self.action("查看保存的工序…").trigger()
        open_typed.assert_called_once_with(self.window, c.cam_get(c.document.id, oid), c.guard())
        self.assertIsNone(self.window._cam_dock)
        self.assertIsNone(self.window._operation_form)
        self.action("启用或停用工序…").trigger()
        dlg = next(item for item in self.window.findChildren(QDialog) if item.isVisible())
        choices = dlg.findChild(QListWidget, "camEnabledOperations")
        self.assertEqual(choices.count(), 2)
        selected = next(i for i in range(choices.count()) if choices.item(i).data(Qt.ItemDataRole.UserRole) == oid)
        self.assertIn("L 形浮雕粗精配方", choices.item(selected).text())
        choices.setCurrentRow(selected)
        QTest.mouseClick(dlg.findChild(QPushButton, "camOperationDisable"), Qt.MouseButton.LeftButton)
        self.assertFalse(c.cam_get(c.document.id, oid)["enabled"])
        self.assertTrue(c.cam_get(c.document.id, planar)["enabled"])
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
