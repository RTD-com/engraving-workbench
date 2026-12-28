"""Real legacy menus and saved planar jobs honor the same explicit exclusions."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

from engraving import cam
from engraving.desktop import WorkbenchWindow
from test_s13_machining_setup import declare
import test_s17_r12_ignored_sources as shared


class LegacyCAMIgnoredSourcesTests(unittest.TestCase):
    Project = shared.S17R12IgnoredSourcesTests
    setUp, fixture, tool, state = Project.setUp, Project.fixture, Project.tool, Project.state
    assign, save_open = Project.assign, Project.save_open

    def call(self, name, *, error=False, **args):
        return self.tool(name, self.c.guard() | args, error=error)

    def row(self, oid):
        return self.tool("cam_get", {"operation_id": oid, "document_id": self.c.document.id})

    def commit_current(self, ids, spec, request_id="allow-explicit"):
        args = dict(entity_ids=ids, spec=spec)
        draft = self.call("cam_preview", **args)
        return self.call("cam_commit", **args, plan_hash=draft["plan_hash"], request_id=request_id)["operation_id"]

    def reject(self, name, code, *, ignored_id=None, **args):
        before = self.state()
        with patch("engraving.commands.cam.preview", side_effect=AssertionError("blocked source reached cutter")):
            result = self.call(name, error=True, **args)
        self.assertEqual(result["code"], code, result)
        if ignored_id:
            self.assertIn(ignored_id, result["message"])
            self.assertIn("忽略", result["message"])
        for key in ("levels", "preview", "refresh_hash", "operations", "plan_hash", "model_hash"):
            self.assertNotIn(key, result)
        self.assertEqual(self.state(), before)

    def assert_levels(self, report, ids, z_levels=(-.75, -1.375)):
        self.assertEqual([level["z_mm"] for level in report["levels"]], list(z_levels))
        for level in report["levels"]:
            self.assertEqual({path["entity_id"] for path in level["paths"]}, set(ids))

    def test_same_layer_input_blocks_new_legacy_preview_and_commit_as_a_whole(self):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                line, arc, frame, other_line, note, closed, spec, _ = self.fixture(far)
                for valid in ([line, arc], [other_line]):
                    preview = self.call("cam_preview", entity_ids=valid, spec=spec)
                    self.assertEqual(preview["entity_ids"], valid)
                    self.assert_levels(preview, valid)
                for ids in ([note], [line, note], [note, line]):
                    self.reject("cam_preview", "ROLE_CONFLICT", ignored_id=note, entity_ids=ids, spec=spec)
                    self.reject("cam_commit", "ROLE_CONFLICT", ignored_id=note, entity_ids=ids, spec=spec,
                                request_id="new-request", plan_hash="a"*64)
                outline = spec | {"mode": "closed_profile", "compensation": "inside"}
                self.assert_levels(self.call("cam_preview", entity_ids=[frame], spec=outline), [frame])
                self.reject("cam_preview", "ROLE_CONFLICT", ignored_id=closed, entity_ids=[frame, closed],
                            spec=outline)
                self.assertEqual(self.c.document.drawing.cam_operations, ())

    def test_saved_role_change_refresh_historical_current_unknown_and_explicit_recovery(self):
        line, _, _, _, note, _, spec, _ = self.fixture(True)
        self.assign({note: None})
        ids = [line, note]
        oid = self.commit_current(ids, spec)
        setup = declare(cam.parameters(spec))
        draft = self.call("preview_machining_setup", operation_id=oid, spec=setup)
        self.call("commit_machining_setup", operation_id=oid, spec=setup,
                  confirmation_token=draft["confirmation_token"])
        original = self.c.document.drawing.cam_operations[0]
        old_guard = self.c.guard()
        refresh = self.call("cam_refresh_preview", operation_id=oid)["refresh_hash"]
        self.assert_levels(self.row(oid)["preview"], ids)
        self.assign({note: "ignore"})
        self.reject("cam_refresh_commit", "STALE_DOCUMENT", operation_id=oid, refresh_hash=refresh, **old_guard)
        history = self.save_open("after-role-edit.cad.json")
        self.assertEqual(history["schema_version"], 9)
        self.assertEqual(self.c.document.drawing.cam_operations[0], original)

        def blocked_saved(dependency_status, reasons):
            before = self.state()
            with patch("engraving.commands.cam.preview", side_effect=AssertionError("old overlay was recalculated")):
                entry = self.row(oid)
                listing = self.tool("cam_list", {"document_id": self.c.document.id})["operations"]
            self.assertEqual(len(listing), 1)
            for row in (entry, listing[0]):
                self.assertEqual(row["entity_ids"], ids)
                self.assertEqual(row["dependency_status"], dependency_status)
                self.assertTrue(row["stale"] and row["enabled"])
                self.assertEqual(row["stale_reasons"], reasons)
                self.assertEqual(row["parameters"]["work_origin_mm"], spec["work_origin_mm"])
            self.assertIsNone(entry["preview"])
            self.reject("cam_refresh_preview", "ROLE_CONFLICT", ignored_id=note, operation_id=oid)
            self.reject("cam_refresh_commit", "ROLE_CONFLICT", ignored_id=note, operation_id=oid,
                        refresh_hash=refresh)
            self.reject("inspect_toolpath_model", "STALE_OPERATION", operation_ids=[oid])
            self.assertEqual(self.state(), before)

        ignored = "OPERATION_SOURCE_IGNORED"
        blocked_saved("changed", [ignored, "OPERATION_DEPENDENCIES_CHANGED"])
        replay = self.call("cam_commit", entity_ids=ids, spec=spec, request_id=original.request_id,
                           plan_hash=original.plan_hash)
        self.assertEqual((replay["operation_id"], replay["replayed"]), (oid, True))
        self.assertEqual(self.c.document.drawing.cam_operations[0], original)
        blocked_saved("changed", [ignored, "OPERATION_DEPENDENCIES_CHANGED"])

        # The previous implementation could seal a current v9 dependency
        # with the ignored role after a refresh. Build that historical state
        # independently, and also read a v7 predecessor with no dependency.
        older = deepcopy(history)
        record, = older["cam_operations"]
        record["dependency_hash"] = cam.canonical_digest({
            "schema": 1, "operation_id": oid, "selected_roles": [[line, "on_line"], [note, "ignore"]],
            "parameters": cam.parameters(spec), "machining_setup": setup})
        bound = self.workspace / "historically-rebound.cad.json"
        bound.write_text(json.dumps(older), encoding="utf-8")
        self.call("open_project", path=bound.name)
        blocked_saved("current", [ignored])
        unbound = self.workspace / "v7-without-dependencies.cad.json"
        older["schema_version"] = 7
        for key in ("enabled", "dependency_hash", "machining_setup"):
            del record[key]
        unbound.write_text(json.dumps(older), encoding="utf-8")
        self.call("open_project", path=unbound.name)
        blocked_saved("unknown", [ignored])

        self.call("open_project", path=bound.name)
        rebound_bytes = bound.read_bytes()
        self.assign({note: None})
        expected = self.row(oid)
        self.assertEqual(expected["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.assertIsNone(expected["preview"])
        before = self.state()
        old_result = self.call("cam_refresh_commit", error=True, operation_id=oid, refresh_hash=refresh)
        self.assertEqual(old_result["code"], "PREVIEW_MISMATCH")
        self.assertNotIn("preview", old_result)
        self.assertEqual(self.state(), before)
        new = self.call("cam_refresh_preview", operation_id=oid)
        self.assertNotEqual(new["refresh_hash"], refresh)
        self.assert_levels(new["preview"], ids)
        fresh = self.call("cam_refresh_commit", operation_id=oid, refresh_hash=new["refresh_hash"])
        self.assertTrue(fresh["changed"])
        self.assert_levels(self.row(oid)["preview"], ids)
        summary = self.call("inspect_toolpath_model", operation_ids=[oid])
        self.assertEqual(summary["operations"][0]["source"]["entity_ids"], ids)
        self.assertEqual(summary["operations"][0]["arc_count"], 2)
        self.assertEqual(bound.read_bytes(), rebound_bytes)

    @staticmethod
    def buttons(dock):
        return {button.text(): button for button in dock.findChildren(QPushButton)}

    @staticmethod
    def action(window, title):
        return next(action for action in window.actions() if action.text() == title)

    def open_drawing_preview(self, window, ids, spec):
        self.c.select_entities(ids)
        self.action(window, "二维刀路预览…").trigger()
        self.app.processEvents()
        dock = window._cam_dock
        mode = next(w for w in dock.findChildren(QComboBox) if w.accessibleName() == "刀路方式")
        mode.setCurrentIndex(mode.findText("线上：单线 / 曲线"))
        fields = {w.accessibleName(): w for w in dock.findChildren(QLineEdit)}
        for key, label in (("work_origin_mm", "工件原点 X,Y (mm)"), ("stock_bounds_mm", "毛坯左,下,右,上 (mm)")):
            fields[label].setText(",".join(map(str, spec[key])))
        return dock

    def open_saved_preview(self, window):
        def choose(_window, _title, _label, names, **_kwargs):
            name, = names
            return name, True
        with patch("engraving.desktop.QInputDialog.getItem", side_effect=choose):
            self.action(window, "查看保存的工序…").trigger()
        self.app.processEvents()
        return window._cam_dock

    def test_actual_desktop_panels_clear_stale_overlay_and_refuse_an_ignored_arc(self):
        self.app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.workspace)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.c = window.commands
        window.show()
        line, arc, _, _, note, _, spec, _ = self.fixture(True)
        for allowed in (True, False, True):
            dock = self.open_drawing_preview(window, [line, arc if allowed else note], spec)
            buttons = self.buttons(dock)
            buttons["计算预览"].click()
            self.app.processEvents()
            self.assertEqual(bool(window.canvas._cam_paths), allowed)
            self.assertEqual(buttons["保存工序"].isEnabled(), allowed)
            if allowed:
                self.assertEqual(len(window.canvas._cam_paths), 2)
                self.c.select_entities([line, note])
                self.app.processEvents()
                self.assertFalse(buttons["保存工序"].isEnabled())
                self.assertFalse(window.canvas._cam_paths or window.canvas._cam_travel)
            else:
                self.assertIn(note, window._cam_status.text())
                self.assertIn("忽略", window._cam_status.text())
            dock.close()
            self.app.processEvents()
            self.assertFalse(window.canvas._cam_paths or window.canvas._cam_travel)
            self.assertFalse(buttons["保存工序"].isEnabled())

        self.assign({note: None})
        oid = self.commit_current([line, note], spec)
        self.open_saved_preview(window)
        self.assertTrue(window.canvas._cam_paths)
        self.assign({note: "ignore"})
        self.app.processEvents()
        self.assertFalse(window.canvas._cam_paths or window.canvas._cam_travel)
        self.save_open("qt-reopened.cad.json")
        dock = self.open_saved_preview(window)
        buttons = self.buttons(dock)
        self.assertFalse(buttons["确认更新原工序"].isEnabled())
        buttons["重算预览"].click()
        self.app.processEvents()
        self.assertFalse(buttons["确认更新原工序"].isEnabled())
        self.assertFalse(window.canvas._cam_paths or window.canvas._cam_travel)
        self.assertIn(note, window._cam_status.text())
        self.assertIn("忽略", window._cam_status.text())
        self.assertEqual([op.id for op in self.c.document.drawing.cam_operations], [oid])
        self.assertIsNone(self.row(oid)["preview"])
