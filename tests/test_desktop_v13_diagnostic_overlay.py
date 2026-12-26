"""V1.3 diagnostic rows identify real source objects without editing selection."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QListWidget, QPushButton

from engraving.desktop import WorkbenchWindow


class DiagnosticSourceOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = WorkbenchWindow(self.workspace)
        self.window.resize(1060, 680)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.canvas = self.window.canvas
        self.c = self.window.commands

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def line(self, a, b, **options):
        return self.c.create_line(a, b, **options, **self.c.guard())["entity_id"]

    def action(self, title):
        next(action for action in self.window.actions() if action.text() == title).trigger()

    def pairs(self):
        a = self.line((0, 0), (14, 0))
        b = self.line((5, -4), (5, 6))
        c = self.line((25, 0), (40, 0))
        self.c.create_layer("reference", **self.c.guard())
        circle = self.c.create_circle((35, 3), 3, layer="reference", **self.c.guard())["entity_id"]
        self.c.update_layer("reference", locked=True, **self.c.guard())
        self.c.create_layer("concealed", **self.c.guard())
        hidden = self.line((8, -3), (8, 3), layer="concealed")
        self.c.update_layer("concealed", off=True, **self.c.guard())
        # A nearby curve must not be inferred from the row's coordinates.
        unrelated = self.line((7, 0.5), (10, 0.5))
        self.c.select_entities([])
        self.assertNotIn(hidden, self.canvas.items_by_id)
        self.assertIn(unrelated, self.canvas.items_by_id)
        self.canvas.fit_all()
        return a, b, c, circle

    def open(self):
        self.action("断口检查")
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        rows = dialog.findChild(QListWidget, "contourIssues")
        self.assertIsNotNone(rows)
        return dialog, rows

    def click_row(self, rows, index):
        item = rows.item(index)
        self.assertIsNotNone(item)
        rows.scrollToItem(item)
        rect = rows.visualItemRect(item)
        self.assertTrue(rect.isValid())
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.assertEqual(rows.selectedItems(), [item])

    def marks(self):
        return tuple((position.x(), -position.y()) for position in self.canvas._marked)

    def refs(self, *ids):
        wanted = tuple(self.canvas.items_by_id[key].path() for key in ids)
        self.assertEqual(self.canvas._preview_references, wanted)
        self.assertEqual(self.canvas._preview, ())
        self.assertFalse(self.canvas.picking)

    def assert_cleared(self):
        self.refs()
        self.assertEqual(self.marks(), ())

    def test_paging_and_category_switch_clear_previous_source_overlays(self):
        ids = [self.line((i, 0), (i, 1)) for i in range(130)]
        self.c.select_entities(ids)
        dialog, rows = self.open()
        categories = dialog.findChild(QComboBox, "diagnosticCategory")
        self.assertEqual(categories.currentData()[0], "unpaired_endpoints")
        self.assertEqual(rows.count(), 256)
        self.click_row(rows, 0)
        self.refs(ids[0])
        dialog.findChild(QPushButton, "contourIssuesNext").click()
        self.refs()
        self.assertEqual(rows.count(), 4)
        self.assertEqual(len(self.marks()), 4)
        self.click_row(rows, 3)
        self.refs(ids[-1])
        categories.setCurrentIndex(0)
        self.assertEqual(rows.count(), 0)
        self.assert_cleared()
        self.assertEqual(self.c.document.selection, tuple(ids))

    def test_clicks_switch_exact_visible_objects_and_return_to_point_overview(self):
        a, b, c, circle = self.pairs()
        drawing = self.c.document.drawing
        baseline = self.c.get_document()
        epoch = self.c.document.selection_epoch
        old_transform = self.canvas.transform()
        scene_ids = tuple(self.canvas.items_by_id)
        dialog, rows = self.open()
        self.assertEqual(rows.count(), 2)
        self.assertEqual(self.marks(), ((5, 0), (35, 0)))
        self.refs()
        self.click_row(rows, 0)
        self.assertEqual(self.marks(), ((5, 0),))
        self.refs(a, b)
        self.click_row(rows, 1)
        self.assertEqual(self.marks(), ((35, 0),))
        self.refs(c, circle)
        reset = dialog.findChild(QPushButton, "contourIssueOverview")
        self.assertIsNotNone(reset)
        QTest.mouseClick(reset, Qt.MouseButton.LeftButton)
        self.assertEqual(rows.selectedItems(), [])
        self.assertEqual(self.marks(), ((5, 0), (35, 0)))
        self.refs()
        self.assertIs(self.c.document.drawing, drawing)
        self.assertEqual(self.c.get_document(), baseline)
        self.assertEqual(self.c.document.selection_epoch, epoch)
        self.assertEqual(self.canvas.transform(), old_transform)
        self.assertEqual(tuple(self.canvas.items_by_id), scene_ids)
        self.assertFalse(self.canvas.scene().selectedItems())

    def test_one_self_crossing_source_is_outlined_once_with_existing_selection(self):
        key = self.c.create_polyline(((-10, -6), (0, 4), (-10, 4), (0, -6)), False,
                                     **self.c.guard())["entity_id"]
        unrelated = self.line((20, 0), (25, 0))
        self.c.select_entities([key])
        state = self.c.get_document()
        epoch = self.c.document.selection_epoch
        _, rows = self.open()
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.item(0).text().count(key), 2)
        self.click_row(rows, 0)
        self.refs(key)
        self.assertEqual(self.marks(), ((-5, -1),))
        self.assertEqual(self.c.document.selection, (key,))
        self.assertEqual(self.c.document.selection_epoch, epoch)
        self.assertEqual(self.c.get_document(), state)
        self.assertTrue(self.canvas.items_by_id[key].isSelected())
        self.assertFalse(self.canvas.items_by_id[unrelated].isSelected())

    def test_selection_aba_invalidates_overlay_and_late_row_change(self):
        ids = self.pairs()
        self.c.select_entities(list(ids))
        dialog, rows = self.open()
        self.click_row(rows, 0)
        self.refs(*ids[:2])
        prior = self.c.guard()
        self.c.select_entities([ids[0]])
        self.c.select_entities(list(ids))
        self.assertEqual(self.c.guard(), prior)
        self.assert_cleared()
        self.click_row(rows, 1)
        self.assert_cleared()
        self.assertIn("重新打开", dialog.findChild(QLabel, "error").text())

    def test_locked_source_layer_hidden_then_undo_does_not_rearm_old_rows(self):
        ids = self.pairs()
        dialog, rows = self.open()
        self.click_row(rows, 1)
        self.refs(*ids[2:])
        self.c.update_layer("reference", off=True, **self.c.guard())
        self.assertNotIn(ids[-1], self.canvas.items_by_id)
        self.assert_cleared()
        self.c.undo(**self.c.guard())
        self.assertIn(ids[-1], self.canvas.items_by_id)
        self.click_row(rows, 0)
        self.assert_cleared()
        self.assertIn("重新打开", dialog.findChild(QLabel, "error").text())

    def test_active_layer_round_trip_clears_and_locks_form_without_edit(self):
        ids = self.pairs()
        self.c.create_layer("active-other", **self.c.guard())
        baseline = self.c.get_document()
        dialog, rows = self.open()
        self.click_row(rows, 0)
        self.refs(*ids[:2])
        self.window.active_layer_box.setCurrentText("active-other")
        self.assert_cleared()
        self.window.active_layer_box.setCurrentText("0")
        self.click_row(rows, 1)
        self.assert_cleared()
        self.assertEqual(self.c.get_document(), baseline)
        self.assertIn("图层", dialog.findChild(QLabel, "error").text())

    def test_hide_close_and_switch_release_ownership_without_clearing_layout_frame(self):
        ids = self.pairs()
        self.canvas.set_layout_frame((-4, -7), (42, 10))
        frame = self.canvas._frame
        dialog, rows = self.open()
        self.click_row(rows, 0)
        self.refs(*ids[:2])
        dialog.hide()
        self.assert_cleared()
        rows.setCurrentRow(1)
        self.assert_cleared()
        dialog.show()
        self.click_row(rows, 0)
        self.refs(*ids[:2])
        self.action("三点圆弧")
        self.assertTrue(self.window._operation_form.isVisible())
        self.assert_cleared()
        self.assertEqual(self.canvas._frame, frame)
        self.window._operation_form.reject()
        diag2, rows2 = self.open()
        self.click_row(rows2, 1)
        self.refs(*ids[2:])
        close = diag2.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close)
        QTest.mouseClick(close, Qt.MouseButton.LeftButton)
        self.assertIsNone(self.window._operation_form)
        self.assert_cleared()
        self.assertEqual(self.canvas._frame, frame)

    def test_same_file_same_revision_reopen_or_change_while_reading_rejects_stale_result(self):
        ids = self.pairs()
        path = self.workspace / "reopen.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.c.open_project(path, **self.c.guard())
        first = self.c.guard()
        self.assertEqual(first["expected_revision"], 0)
        dialog, rows = self.open()
        self.click_row(rows, 0)
        self.refs(*ids[:2])
        self.c.open_project(path, **self.c.guard())
        self.assertNotEqual(self.c.guard()["document_id"], first["document_id"])
        self.assertEqual(self.c.guard()["expected_revision"], first["expected_revision"])
        self.click_row(rows, 1)
        self.assert_cleared()
        self.assertIn("重新打开", dialog.findChild(QLabel, "error").text())
        dialog.reject()

        inspect = self.c.inspect_contours

        def while_reading(*args, **kwargs):
            old = inspect(*args, **kwargs)
            self.c.select_entities([ids[0]])
            self.c.select_entities([])
            return old

        with patch.object(self.c, "inspect_contours", side_effect=while_reading):
            self.action("断口检查")
        self.assertIsNone(self.window._operation_form)
        self.assert_cleared()
        self.assertIn("检查", self.window.status.text())

    def test_new_command_during_inspection_keeps_its_own_preview(self):
        key, _, _, _ = self.pairs()
        self.c.select_entities([key])
        baseline = self.c.get_document()
        inspect = self.c.inspect_contours
        next_form = None
        next_preview = ()

        def while_reading(*args, **kwargs):
            nonlocal next_form, next_preview
            old = inspect(*args, **kwargs)
            self.action("偏移")
            next_form = self.window._operation_form
            button = next_form.findChild(QPushButton, "commandPreview")
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            next_preview = self.canvas._preview
            self.assertTrue(next_preview)
            return old

        with patch.object(self.c, "inspect_contours", side_effect=while_reading):
            self.action("断口检查")
        self.assertIs(self.window._operation_form, next_form)
        self.assertEqual(next_form.windowTitle(), "偏移")
        self.assertTrue(next_form.isVisible())
        self.assertEqual(self.canvas._preview, next_preview)
        self.assertFalse(self.canvas._preview_references)
        self.assertEqual(self.marks(), ())
        self.assertEqual(self.c.get_document(), baseline)


if __name__ == "__main__":
    unittest.main()
