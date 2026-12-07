"""Revision-checked, offline ordering of saved CAM operations."""

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError

SPEC = dict(mode="on_line", tool_diameter_mm=4, depth_mm=2,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[0, 0, 70, 40])


def make_operations(commands):
    operation_ids = []
    for index in range(1, 4):
        identifier = commands.create_line((10 * index, 5), (10 * index, 30),
                                          **commands.guard())["entity_id"]
        guard = commands.guard()
        plan = commands.cam_preview([identifier], SPEC, **guard)
        operation_ids.append(commands.cam_commit([identifier], SPEC, **guard,
                              plan_hash=plan["plan_hash"], request_id=f"order-{index}")["operation_id"])
    return operation_ids


def current_order(commands):
    return [item["operation_id"] for item in commands.cam_list(commands.document.id)["operations"]]


class CamOrderTests(unittest.TestCase):
    def test_reorder_is_one_edit_and_survives_save_reopen(self):
        c = Commands()
        ordered = make_operations(c)
        guard = c.guard()
        previews = {i: c.cam_get(c.document.id, i)["preview"] for i in ordered}
        reverse = ordered[::-1]
        self.assertFalse(c.cam_reorder(ordered, **guard)["changed"])
        self.assertEqual(c.guard(), guard)
        result = c.cam_reorder(reverse, **guard)
        self.assertTrue(result["changed"])
        self.assertEqual(result["revision"], guard["expected_revision"] + 1)
        self.assertEqual(current_order(c), reverse)
        self.assertEqual({i: c.cam_get(c.document.id, i)["preview"] for i in ordered}, previews)
        c.undo(**c.guard())
        self.assertEqual(current_order(c), ordered)
        c.redo(**c.guard())
        self.assertEqual(current_order(c), reverse)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ordered.cad.json"
            c.save_project_as(path, **c.guard())
            reopened = Commands()
            reopened.open_project(path, **reopened.guard())
            self.assertEqual(current_order(reopened), reverse)

    def test_bad_orders_and_stale_revision_do_not_write(self):
        c = Commands()
        ids = make_operations(c)
        guard = c.guard()
        for invalid in (ids[:-1], [ids[0], ids[0], ids[2]], [*ids[:2], "unknown"]):
            with self.assertRaises(WorkbenchError) as exc:
                c.cam_reorder(invalid, **guard)
            self.assertEqual(exc.exception.code, "INVALID_OPERATION_ORDER")
            self.assertEqual(c.guard(), guard)
            self.assertEqual(current_order(c), ids)
        c.cam_reorder(ids[::-1], **guard)
        with self.assertRaises(WorkbenchError) as exc:
            c.cam_reorder(ids, **guard)
        self.assertEqual(exc.exception.code, "STALE_DOCUMENT")
        self.assertEqual(current_order(c), ids[::-1])

    def test_desktop_cancel_and_apply_then_mcp_reorder(self):
        from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                window.show()
                c = window.commands
                ids = make_operations(c)

                def move_and_finish(button):
                    window.open_cam_reorder()
                    dialog = window._operation_form
                    app.processEvents()
                    next(w for w in dialog.findChildren(QPushButton) if w.text() == "下移").click()
                    self.assertEqual(current_order(c), ids)
                    dialog.findChild(QDialogButtonBox).button(button).click()
                    app.processEvents()

                move_and_finish(QDialogButtonBox.StandardButton.Cancel)
                self.assertEqual(current_order(c), ids)
                move_and_finish(QDialogButtonBox.StandardButton.Ok)
                self.assertEqual(current_order(c), [ids[1], ids[0], ids[2]])

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                               {"ok": True, "result": c.call_local(name, args, ws)}):
                        result = await make_server(root).call_tool("cam_reorder", {
                            "operation_ids": ids, **c.guard()})
                        self.assertEqual(result.structured_content["result"]["operation_ids"], ids)
                asyncio.run(run())
                self.assertEqual(current_order(c), ids)
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
