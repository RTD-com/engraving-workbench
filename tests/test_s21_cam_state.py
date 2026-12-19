"""Synthetic saved CAM state, legacy files, output gates and real Qt/MCP entry points."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing, declare

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def attached(c, entity_id, label, *, configured=True):
    op = attach_existing(c, [entity_id], SPEC | {"stock_bounds_mm": [0, 0, 60, 50]}, request_id=label)
    if configured:
        params = c.get_machining_setup(op, **c.guard())["parameters"]
        setting = declare(params, label)
        draft = c.preview_machining_setup(op, setting, **c.guard())
        c.commit_machining_setup(op, setting, draft["confirmation_token"], **c.guard())
    return op


def independent_pair(c):
    a = c.create_line((-4, 9), (5, 12), **c.guard())["entity_id"]
    b = c.create_arc((11, 13), (15, 18), (21, 15), **c.guard())["entity_id"]
    first = attached(c, a, "diagonal")
    second = attached(c, b, "open-arc")
    return (a, b), (first, second)


class S21CamStateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = Commands()

    def state(self):
        c = self.c
        return c.get_document(), c.document.drawing, c.document.selection, dict(
            (p.name, p.read_bytes()) for p in self.root.iterdir() if p.is_file())

    def refuses(self, code, fn, *args, **options):
        before = self.state()
        with self.assertRaises(WorkbenchError) as issue:
            fn(*args, **options)
        self.assertEqual(issue.exception.code, code)
        self.assertEqual(before, self.state())

    def row(self, operation_id):
        return self.c.cam_get(self.c.document.id, operation_id)

    def test_disable_guard_group_exclusion_order_idempotency_and_revision_bound_pages(self):
        c = self.c
        (first_entity, _), (one, two) = independent_pair(c)
        guard_before = c.guard()
        before = c.inspect_toolpath_model([two, one], **guard_before)
        self.assertEqual([row["operation_id"] for row in before["operations"]], [one, two])
        c.select_entities([first_entity])
        record = c.document.drawing.cam_operations[0]
        self.assertEqual(c.cam_set_enabled(one, False, **c.guard())["changed"], True)
        changed = c.get_document()
        self.assertEqual(c.document.drawing.cam_operations[0], replace(record, enabled=False))
        self.assertFalse(c.cam_set_enabled(one, False, **c.guard())["changed"])
        self.assertEqual(c.get_document(), changed)
        self.assertEqual(c.document.selection, (first_entity,))
        self.refuses("INVALID_ARGUMENT", c.cam_set_enabled, one, 0, **c.guard())
        self.refuses("STALE_DOCUMENT", c.cam_set_enabled, one, True, **guard_before)
        self.refuses("UNKNOWN_OPERATION", c.cam_set_enabled, "missing", False, **c.guard())
        stopped = self.row(one)
        self.assertEqual((stopped["enabled"], stopped["stale"], stopped["dependency_status"], stopped["preview"]),
                         (False, False, "current", None))
        with patch("engraving.cam.preview", side_effect=AssertionError("partial plan")):
            self.refuses("DISABLED_OPERATION", c.inspect_toolpath_model, [two, one], **c.guard())
            self.refuses("DISABLED_OPERATION", c.read_toolpath_model_steps, [one, two], two,
                         before["model_hash"], **c.guard())
            self.refuses("UNKNOWN_OPERATION", c.inspect_toolpath_model, [one, "nonexistent"], **c.guard())
            self.refuses("DISABLED_OPERATION", c.cam_refresh_preview, one, **c.guard())
        self.assertIn("DISABLED_OPERATION", c.cam_check_setup(**c.guard())["blocker_codes"])
        self.assertEqual(c.cam_commit([first_entity], self.row(one)["parameters"], **guard_before,
                                     plan_hash=record.plan_hash, request_id=record.request_id)["operation_id"], one)
        c.cam_reorder([two, one], **c.guard())
        self.assertEqual([x["operation_id"] for x in c.cam_list(c.document.id)["operations"]], [two, one])
        c.undo(**c.guard())
        c.undo(**c.guard())
        self.assertTrue(self.row(one)["enabled"])
        self.refuses("PREVIEW_MISMATCH", c.read_toolpath_model_steps, [one, two], one,
                     before["model_hash"], **c.guard())
        c.redo(**c.guard())
        c.redo(**c.guard())
        self.assertFalse(self.row(one)["enabled"])
        dxf = self.root / "geometry-only.dxf"
        self.assertEqual(c.export_dxf(dxf, **c.guard())["entity_count"], 2)
        self.assertTrue(dxf.exists())
        target = self.root / "disabled.cad.json"
        c.save_project_as(target, **c.guard())
        c.open_project(target, **c.guard())
        self.assertEqual([x["operation_id"] for x in c.cam_list(c.document.id)["operations"]], [two, one])
        self.assertEqual((self.row(one)["enabled"], self.row(one)["stale"]), (False, False))

    def test_related_change_missing_sources_and_explicit_recompute_are_orthogonal_to_enable(self):
        c = self.c
        (first, second), (one, two) = independent_pair(c)
        stray = c.create_line((2, 20), (4, 24), **c.guard())["entity_id"]
        c.move_entities([stray], (1, .5), **c.guard())
        c.set_contour_roles([{"entity_id": stray, "role": "ignore"}], **c.guard())
        self.assertFalse(self.row(one)["stale"])
        self.assertFalse(self.row(two)["stale"])
        c.cam_set_enabled(one, False, **c.guard())
        c.set_contour_roles([{"entity_id": first, "role": "on_line"}], **c.guard())
        c.move_entities([first], (.75, .25), **c.guard())
        self.assertEqual(self.row(one)["stale_reasons"], ["OPERATION_GEOMETRY_CHANGED", "OPERATION_DEPENDENCIES_CHANGED"])
        self.assertFalse(self.row(one)["enabled"])
        self.assertFalse(self.row(two)["stale"])
        c.cam_set_enabled(one, True, **c.guard())
        self.assertTrue(self.row(one)["enabled"])
        self.assertTrue(self.row(one)["stale"])
        self.refuses("STALE_OPERATION", c.inspect_toolpath_model, [two, one], **c.guard())
        guard = c.guard()
        planned = c.cam_refresh_preview(one, **guard)
        c.cam_reorder([two, one], **c.guard())
        self.refuses("STALE_DOCUMENT", c.cam_refresh_commit, one, **guard, refresh_hash=planned["refresh_hash"])
        self.refuses("PREVIEW_MISMATCH", c.cam_refresh_commit, one, **c.guard(), refresh_hash=planned["refresh_hash"])
        new = c.cam_refresh_preview(one, **c.guard())
        c.cam_refresh_commit(one, **c.guard(), refresh_hash=new["refresh_hash"])
        self.assertFalse(self.row(one)["stale"])
        self.assertEqual(self.row(one)["preview"], new["preview"])
        updated = deepcopy(c.get_machining_setup(one, **c.guard())["setup"])
        updated["stock"]["thickness_mm"] += .25
        setting = c.preview_machining_setup(one, updated, **c.guard())
        c.commit_machining_setup(one, updated, setting["confirmation_token"], **c.guard())
        self.assertEqual(self.row(one)["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.assertFalse(self.row(two)["stale"])
        doc = c.document
        doc.edit(replace(doc.drawing, entities=tuple(row for row in doc.drawing.entities if row.id != second)))
        self.assertIn("MISSING_OPERATION_GEOMETRY", self.row(two)["stale_reasons"])
        self.refuses("MISSING_OPERATION_GEOMETRY", c.cam_refresh_preview, two, **c.guard())

    def test_v8_verifiable_geometry_unknown_dependency_and_strict_v9(self):
        c = self.c
        (first, _), (one, two) = independent_pair(c)
        new = self.root / "actual.cad.json"
        c.save_project_as(new, **c.guard())
        raw = json.loads(new.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema_version"], 9)
        legacy = deepcopy(raw)
        legacy["schema_version"] = 8
        for row in legacy["cam_operations"]:
            del row["enabled"]
            del row["dependency_hash"]
        old = self.root / "legacy.cad.json"
        old.write_text(json.dumps(legacy), encoding="utf-8")
        c.open_project(old, **c.guard())
        row = self.row(one)
        self.assertTrue(row["enabled"])
        self.assertFalse(row["stale"])
        self.assertEqual(row["dependency_status"], "unknown")
        self.assertIsNone(row["preview"])
        self.assertEqual(c.get_machining_setup(one, **c.guard())["status"], "declared")
        self.refuses("UNKNOWN_OPERATION_DEPENDENCIES", c.inspect_toolpath_model, [one, two], **c.guard())
        again = self.root / "legacy-copy.cad.json"
        c.save_project_as(again, **c.guard())
        self.assertEqual(json.loads(again.read_text(encoding="utf-8"))["schema_version"], 8)
        c.move_entities([first], (.5, .5), **c.guard())
        self.assertEqual(self.row(one)["stale_reasons"], ["OPERATION_GEOMETRY_CHANGED"])
        c.undo(**c.guard())
        token = c.cam_refresh_preview(one, **c.guard())["refresh_hash"]
        self.assertTrue(c.cam_refresh_commit(one, **c.guard(), refresh_hash=token)["changed"])
        self.assertEqual(self.row(one)["dependency_status"], "current")
        self.assertEqual(self.row(two)["dependency_status"], "unknown")
        self.assertEqual(c.inspect_toolpath_model([one], **c.guard())["operation_count"], 1)
        c.save_project_as(self.root / "rebound.cad.json", **c.guard())
        for field, value in (("enabled", 1), ("enabled", None), ("dependency_hash", "X" * 64),
                             ("dependency_hash", 12), ("new", False)):
            with self.subTest(field=field, value=value):
                broken = deepcopy(raw)
                broken["cam_operations"][0][field] = value
                invalid = self.root / "wrong.cad.json"
                invalid.write_text(json.dumps(broken), encoding="utf-8")
                self.refuses("INVALID_FILE", c.open_project, invalid, **c.guard())

    def test_desktop_toggle_and_registered_strict_mcp_share_state(self):
        from PySide6.QtCore import QCoreApplication, QEvent, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QPushButton
        from engraving.cam_operation_panel import DIALOG_TITLE, MENU_TITLE
        from engraving.desktop import WorkbenchWindow

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        c = self.c = window.commands
        (entity, _), (one, two) = independent_pair(c)
        c.select_entities([entity])
        action = next(a for a in window.actions() if a.text() == MENU_TITLE)
        action.trigger()
        app.processEvents()
        dialog = next(d for d in window.findChildren(QDialog) if d.windowTitle() == DIALOG_TITLE and d.isVisible())
        operations = dialog.findChild(QListWidget, "camEnabledOperations")
        stop = dialog.findChild(QPushButton, "camOperationDisable")
        start = dialog.findChild(QPushButton, "camOperationEnable")
        self.assertEqual(operations.currentRow(), -1)
        self.assertFalse(stop.isEnabled())
        operations.setCurrentRow(0)
        self.assertTrue(stop.isEnabled())
        self.assertFalse(start.isEnabled())
        QTest.mouseClick(stop, Qt.MouseButton.LeftButton)
        self.assertFalse(self.row(one)["enabled"])
        self.assertFalse(self.row(one)["stale"])
        self.assertTrue(self.row(two)["enabled"])

        def request(ws, tool, args):
            msg = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), msg)

        async def wire():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                result = await api.call_tool("cam_set_enabled", dict(operation_id=one, enabled=True, **c.guard()))
                out = result.structured_content["result"]
                self.assertEqual(out, {"operation_id": one, "enabled": True, "changed": True, "revision": c.document.revision})
                listed = await api.call_tool("cam_list", {"document_id": c.document.id})
                self.assertTrue(listed.structured_content["result"]["operations"][0]["enabled"])
        # The in-process test bridge can dispatch in a worker; the real
        # desktop local server refreshes widgets on their own Qt thread.
        with patch.object(c, "on_change", None):
            asyncio.run(wire())
        window.refresh()
        self.assertTrue(self.row(one)["enabled"])
        self.assertEqual(c.document.selection, (entity,))
        self.assertEqual(list(self.root.iterdir()), [])
