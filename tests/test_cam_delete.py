"""Deletion only affects a saved offline operation, not its drawings."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_cam_order import current_order, make_operations


class CamDeleteTests(unittest.TestCase):
    def test_reordered_middle_delete_undo_redo_and_reopen(self):
        c = Commands()
        first, middle, last = make_operations(c)
        expected = [last, middle, first]
        c.cam_reorder(expected, **c.guard())
        geometry = c.document.drawing.entities
        before = {i: c.cam_get(c.document.id, i)["preview"] for i in expected}
        guard = c.guard()
        self.assertEqual(c.cam_delete(middle, **guard),
                         {"revision": guard["expected_revision"] + 1, "operation_id": middle, "deleted": True})
        self.assertEqual(current_order(c), [last, first])
        self.assertEqual(c.document.drawing.entities, geometry)
        self.assertEqual({i: c.cam_get(c.document.id, i)["preview"] for i in (last, first)},
                         {i: before[i] for i in (last, first)})
        c.undo(**c.guard())
        self.assertEqual(current_order(c), expected)
        self.assertEqual(c.cam_get(c.document.id, middle)["preview"], before[middle])
        c.redo(**c.guard())
        self.assertEqual(current_order(c), [last, first])
        self.assertEqual(c.document.drawing.entities, geometry)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "delete.cad.json"
            c.save_project_as(p, **c.guard())
            reopened = Commands()
            reopened.open_project(p, **reopened.guard())
            self.assertEqual(current_order(reopened), [last, first])
            self.assertEqual(reopened.document.drawing.entities, geometry)

    def test_bad_id_and_stale_requests_do_not_write(self):
        c = Commands()
        ids = make_operations(c)
        guard = c.guard()
        for identifier, code in (("", "INVALID_ARGUMENT"), (ids[1][:8], "UNKNOWN_OPERATION"),
                                 ("does-not-exist", "UNKNOWN_OPERATION")):
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as raised:
                    c.cam_delete(identifier, **guard)
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(current_order(c), ids)
                self.assertEqual(c.guard(), guard)
        c.cam_delete(ids[1], **guard)
        new = c.guard()
        for old_guard, code in ((guard, "STALE_DOCUMENT"), (new, "UNKNOWN_OPERATION")):
            with self.assertRaises(WorkbenchError) as raised:
                c.cam_delete(ids[1], **old_guard)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(c.guard(), new)
            self.assertEqual(current_order(c), [ids[0], ids[2]])

    def test_desktop_confirmation_and_mcp_delete(self):
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                c = window.commands
                ids = make_operations(c)

                def choose_first(parent, title, label, choices, **kwargs):
                    return choices[0], True

                with patch.object(QInputDialog, "getItem", side_effect=choose_first):
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as box:
                        window.delete_saved_cam_operation()
                        self.assertIn(ids[0], box.call_args.args[2])
                        self.assertEqual(box.call_args.args[-1], QMessageBox.StandardButton.Cancel)
                    self.assertEqual(current_order(c), ids)
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                        window.delete_saved_cam_operation()
                self.assertEqual(current_order(c), ids[1:])

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                               {"ok": True, "result": c.call_local(name, args, ws)}):
                        reply = await make_server(root).call_tool("cam_delete", {
                            "operation_id": ids[2], **c.guard()})
                        self.assertEqual(reply.structured_content["result"]["operation_id"], ids[2])
                asyncio.run(run())
                self.assertEqual(current_order(c), ids[1:2])
                self.assertEqual(len(c.document.drawing.entities), 3)
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
