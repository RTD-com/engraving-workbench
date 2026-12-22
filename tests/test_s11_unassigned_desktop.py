"""Exercise the actual contour menu and the registered MCP tool on one document."""

import unittest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QListWidget, QPushButton

from engraving.desktop import WorkbenchWindow
from s11_support import ContourMcpMixin


class UnassignedDesktopTests(ContourMcpMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.window = WorkbenchWindow(self.workspace)
        self.c = self.window.commands
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()

    def open_list(self):
        action = next((a for a in self.window.actions() if a.text() == "定位未分类轮廓…"), None)
        self.assertIsNotNone(action)
        action.trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        return dialog, dialog.findChild(QListWidget, "unassignedContours")

    def test_pick_second_page_by_id_and_invalidate_stale_list(self):
        ids = [self.c.create_line([0, 0], [1, 2], **self.c.guard())["entity_id"] for _ in range(52)]
        self.c.set_contour_roles([dict(entity_id=ids[0], role="ignore")], **self.c.guard())
        self.c.select_entities([ids[0]])
        guard = self.c.guard()
        dialog, rows = self.open_list()
        self.assertEqual(rows.count(), 50)
        dialog.findChild(QPushButton, "unassignedNext").click()
        self.assertEqual(rows.count(), 1)
        result = self.tool("list_contour_roles", dict(offset=50, unassigned_only=True, **guard))
        key = result["roles"][0]["entity_id"]
        self.assertEqual(key, ids[-1])
        self.assertEqual(rows.item(0).data(Qt.ItemDataRole.UserRole), key)
        self.assertEqual(self.c.document.selection, (ids[0],))
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton,
                         pos=rows.visualItemRect(rows.item(0)).center())
        self.assertEqual(self.c.document.selection, (key,))
        self.assertTrue(self.window.canvas.items_by_id[key].isSelected())
        self.assertEqual(self.c.guard(), guard)
        dialog, rows = self.open_list()
        self.c.set_contour_roles([dict(entity_id=key, role="outline")], **guard)
        self.assertIsNot(self.window._operation_form, dialog)
        _, rows = self.open_list()
        self.assertEqual(rows.count(), 50)
        self.assertFalse(self.window._operation_form.findChild(QPushButton, "unassignedNext").isEnabled())

    def test_hidden_objects_are_accounted_for_without_exposing_layer(self):
        self.c.create_layer("Hidden", **self.c.guard())
        key = self.c.create_circle([1, 1], 2, layer="Hidden", **self.c.guard())["entity_id"]
        self.c.update_layer("Hidden", off=True, **self.c.guard())
        _, rows = self.open_list()
        self.assertEqual(rows.count(), 1)
        self.assertIn("隐藏", rows.item(0).text())
        self.assertFalse(rows.item(0).flags() & Qt.ItemFlag.ItemIsEnabled)
        self.assertNotIn(key, self.window.canvas.items_by_id)

    def test_diagnosis_pages_preserve_cross_object_pairs_without_reselecting(self):
        ids = [self.c.create_line([0, 0], [1, 2], **self.c.guard())["entity_id"] for _ in range(24)]
        self.c.select_entities(ids)
        guard = self.c.guard()
        action = next(a for a in self.window.actions() if a.text() == "断口检查")
        action.trigger()
        dialog = self.window._operation_form
        rows = dialog.findChild(QListWidget, "contourIssues")
        self.assertEqual(rows.count(), 256)
        more = dialog.findChild(QPushButton, "contourIssuesNext")
        self.assertIsNotNone(more)
        more.click()
        self.assertEqual(rows.count(), 20)
        self.assertFalse(more.isEnabled())
        dialog.findChild(QPushButton, "contourIssuesPrevious").click()
        self.assertEqual(rows.count(), 256)
        self.assertEqual(self.c.guard(), guard)
        self.assertEqual(self.c.document.selection, tuple(ids))

    def test_single_open_segment_shows_two_locatable_endpoints(self):
        self.c.create_line([0, 0], [1, 2], **self.c.guard())
        next(a for a in self.window.actions() if a.text() == "断口检查").trigger()
        dialog = self.window._operation_form
        menu = dialog.findChild(QComboBox, "diagnosticCategory")
        self.assertIsNotNone(menu)
        self.assertIn("未配对端点 2", menu.currentText())
        self.assertEqual(dialog.findChild(QListWidget, "contourIssues").count(), 2)

    def test_cancel_or_switch_invalidates_shared_preview(self):
        from engraving.document import WorkbenchError
        a, b = [self.c.create_line([x, 0], [x+1, 0], **self.c.guard())["entity_id"] for x in range(2)]
        self.c.select_entities([a, b])
        spec = dict(operation="join", entity_ids=[a, b])
        guard = self.c.guard()
        old = self.c.preview_contour_repair(spec, **guard)["confirmation_token"]
        self.open_list()
        with self.assertRaises(WorkbenchError) as caught:
            self.c.confirm_contour_repair(spec, old, **guard)
        self.assertEqual(caught.exception.code, "PREVIEW_MISMATCH")
