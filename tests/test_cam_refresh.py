"""A saved offline CAM operation may be refreshed, never silently replaced."""
import asyncio
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_cam_order import SPEC, current_order, make_operations


def new_target(c):
    entity = c.create_line((20, 5), (20, 30), **c.guard())["entity_id"]
    guard = c.guard()
    plan = c.cam_preview([entity], SPEC, **guard)
    retry = {"entity_ids": [entity], "spec": SPEC, **guard,
             "plan_hash": plan["plan_hash"], "request_id": "create-target"}
    return entity, c.cam_commit(**retry)["operation_id"], retry


class CamRefreshTests(unittest.TestCase):
    def test_refresh_reorders_nothing_preserves_creation_retry_and_reopens(self):
        c = Commands()
        others = make_operations(c)
        entity, target, retry = new_target(c)
        order = [others[2], target, others[0], others[1]]
        c.cam_reorder(order, **c.guard())
        old = c.cam_get(c.document.id, target)
        c.move_entities([entity], (3, 0), **c.guard())
        guard, before = c.guard(), c.document.drawing
        self.assertTrue(c.cam_get(c.document.id, target)["stale"])
        self.assertIsNone(c.cam_get(c.document.id, target)["preview"])
        draft = c.cam_refresh_preview(target, **guard)
        self.assertTrue(draft["stale"])
        self.assertEqual(draft["preview"]["parameters"], old["parameters"])
        first = draft["preview"]["levels"][0]["paths"][0]
        self.assertEqual(first["motions"][0]["from_mm"][:2], [23, 5])
        self.assertEqual((c.document.drawing, c.guard()), (before, guard))
        self.assertEqual(c.cam_refresh_commit(target, **guard, refresh_hash=draft["refresh_hash"]),
                         {"operation_id": target, "revision": guard["expected_revision"] + 1, "changed": True})
        self.assertEqual(current_order(c), order)
        self.assertEqual(c.document.drawing.entities, before.entities)
        self.assertEqual([o for o in c.document.drawing.cam_operations if o.id != target],
                         [o for o in before.cam_operations if o.id != target])
        self.assertEqual(c.cam_get(c.document.id, target)["preview"], draft["preview"])
        now = c.guard()
        self.assertEqual(c.cam_commit(**retry),
                         {"operation_id": target, "revision": now["expected_revision"], "replayed": True})
        same = c.cam_refresh_preview(target, **now)
        self.assertFalse(same["stale"])
        self.assertFalse(c.cam_refresh_commit(target, **now, refresh_hash=same["refresh_hash"])["changed"])
        self.assertEqual(c.guard(), now)
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before)
        self.assertTrue(c.cam_get(c.document.id, target)["stale"])
        c.redo(**c.guard())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "refreshed.cad.json"
            c.save_project_as(path, **c.guard())
            reopened = Commands()
            reopened.open_project(path, **reopened.guard())
            self.assertEqual(current_order(reopened), order)
            self.assertEqual(reopened.cam_get(reopened.document.id, target)["preview"], draft["preview"])

    def test_declines_mismatched_token_old_revision_invalid_or_missing_geometry(self):
        c = Commands()
        other = make_operations(c)[0]
        entity, target, _ = new_target(c)
        c.move_entities([entity], (3, 0), **c.guard())
        guard = c.guard()
        token = c.cam_refresh_preview(target, **guard)["refresh_hash"]

        def reject(code, command, *args, **kwargs):
            snapshot = (c.guard(), c.document.drawing)
            with self.assertRaises(WorkbenchError) as raised:
                command(*args, **kwargs)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual((c.guard(), c.document.drawing), snapshot)

        reject("PREVIEW_MISMATCH", c.cam_refresh_commit, other, **guard, refresh_hash=token)
        reject("PREVIEW_MISMATCH", c.cam_refresh_commit, target, **guard, refresh_hash="f" * 64)
        reject("UNKNOWN_OPERATION", c.cam_refresh_preview, target[:8], **guard)
        c.move_entities([entity], (80, 0), **guard)
        reject("STALE_DOCUMENT", c.cam_refresh_commit, target, **guard, refresh_hash=token)
        reject("OUT_OF_BOUNDS", c.cam_refresh_preview, target, **c.guard())
        # Leave the other lines and saved operation in place. They must not substitute for the missing ID.
        doc = c.document
        doc.edit(replace(doc.drawing, entities=tuple(e for e in doc.drawing.entities if e.id != entity)))
        reject("MISSING_OPERATION_GEOMETRY", c.cam_refresh_preview, target, **c.guard())
        reject("MISSING_OPERATION_GEOMETRY", c.cam_refresh_commit, target, **c.guard(), refresh_hash=token)

    def test_desktop_preview_then_explicit_update_and_mcp_match(self):
        from PySide6.QtWidgets import QApplication, QInputDialog, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                c = window.commands
                entity, target, _ = new_target(c)
                c.move_entities([entity], (3, 0), **c.guard())

                def choose(parent, title, label, choices, **kwargs):
                    return choices[0], True

                def wire(name, **args):
                    async def run():
                        with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, params:
                                   {"ok": True, "result": c.call_local(name, params, ws)}):
                            reply = await make_server(root).call_tool(name, args)
                            return reply.structured_content["result"]
                    return asyncio.run(run())

                with patch.object(QInputDialog, "getItem", side_effect=choose):
                    window.open_saved_cam_preview()
                buttons = {w.text(): w for w in window._cam_dock.findChildren(QPushButton)}
                calculate, apply = buttons["重算预览"], buttons["确认更新原工序"]
                self.assertFalse(apply.isEnabled())
                original = c.guard()
                calculate.click()
                self.assertTrue(apply.isEnabled())
                self.assertEqual(c.guard(), original)
                self.assertEqual(window.canvas._cam_paths[0].boundingRect().left(), 23)
                draft = wire("cam_refresh_preview", operation_id=target, **original)
                self.assertEqual(draft, c.cam_refresh_preview(target, **original))
                # A further edit invalidates the shown preview, rather than applying an outdated result.
                c.move_entities([entity], (1, 0), **c.guard())
                current = c.guard()
                self.assertFalse(apply.isEnabled())
                self.assertFalse(window.canvas._cam_paths)
                apply.click()
                self.assertFalse(apply.isEnabled())
                self.assertEqual(c.guard(), current)
                calculate.click()
                self.assertTrue(apply.isEnabled())
                window._cam_dock.hide()
                app.processEvents()
                self.assertFalse(apply.isEnabled())
                self.assertFalse(window.canvas._cam_paths)
                apply.click()
                self.assertEqual(c.guard(), current)
                window._cam_dock.show()
                calculate.click()
                self.assertTrue(apply.isEnabled())
                apply.click()
                self.assertEqual(c.cam_get(c.document.id, target)["stale"], False)
                saved = c.cam_get(c.document.id, target)["preview"]
                c.undo(**c.guard())
                guard = c.guard()
                draft = wire("cam_refresh_preview", operation_id=target, **guard)
                self.assertEqual(draft["preview"], saved)
                result = wire("cam_refresh_commit", operation_id=target, **guard, refresh_hash=draft["refresh_hash"])
                self.assertTrue(result["changed"])
                self.assertEqual(c.cam_get(c.document.id, target)["preview"], saved)
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
