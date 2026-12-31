"""Display-only regression for two accepted main-line CAM labels; no path generation."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QListWidget

from engraving.desktop import WorkbenchWindow
from engraving.relief_job import PLANAR


class CamPreviewLabelTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        root = Path(self.enterContext(TemporaryDirectory()))
        self.window = WorkbenchWindow(root)
        self.addCleanup(self.app.processEvents)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.app.processEvents()

    def test_reopened_preview_resets_legend_for_the_actual_mode(self):
        w = self.window
        guard = w.commands.guard()
        drawing = w.commands.document.drawing
        panel = w._make_cam_panel()
        self.assertIsNotNone(panel)
        dock, layout, form, depth = panel
        form.addRow("预览深度", depth)
        layout.addWidget(w._cam_status)
        dock.show()

        # This fixture exercises only the saved-preview display adapter.
        # Empty path rows intentionally do not run or simulate machining.
        drill = {"parameters": {"mode": "drill_points", "work_origin_mm": [0, 0]},
                 "levels": [{"z_mm": -1, "paths": []}]}
        contour = {"parameters": {"mode": "on_line", "work_origin_mm": [0, 0]},
                   "levels": [{"z_mm": -1, "paths": []}, {"z_mm": -2, "paths": []}]}
        w._render_cam_level(drill, depth)
        self.assertIn("1 层 · 绿实线钻孔投影", w._cam_status.text())
        w._render_cam_level(contour, depth)
        self.assertIn("2 层 · 绿实线刀心", w._cam_status.text())
        self.assertNotIn("钻孔投影", w._cam_status.text())
        self.assertEqual(depth.count(), 2)
        self.assertIn("仅离线预览", w._cam_status.text())
        self.assertEqual(w.commands.guard(), guard)
        self.assertIs(w.commands.document.drawing, drawing)

    def test_reorder_labels_nested_mode_and_preserves_operation_identity(self):
        w = self.window
        guard = w.commands.guard()
        drawing = w.commands.document.drawing
        rows = [{"operation_id": name, "kind": PLANAR, "parameters": {"mode": mode},
                 "entity_ids": [], "enabled": True, "stale": False,
                 "stale_reasons": [], "dependency_status": "current"}
                for name, mode in (("nested-reference", "nested_cutout_pocket"),
                                   ("line-reference", "on_line"))]
        with patch.object(w.commands, "cam_list", return_value={
                "revision": w.commands.document.revision, "operations": rows}), \
                patch.object(w.commands, "cam_reorder") as reorder:
            w.open_cam_reorder()
            self.app.processEvents()
            dialog = w._operation_form
            self.assertIsNotNone(dialog)
            choices = dialog.findChild(QListWidget)
            self.assertIsNotNone(choices)
            self.assertEqual(choices.count(), 2)
            self.assertIn("嵌套凹区口袋", choices.item(0).text())
            self.assertNotIn("nested_cutout_pocket", choices.item(0).text())
            self.assertIn("线上", choices.item(1).text())
            self.assertEqual([choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(2)],
                             [row["operation_id"] for row in rows])
            dialog.reject()
            reorder.assert_not_called()
        self.assertEqual(w.commands.guard(), guard)
        self.assertIs(w.commands.document.drawing, drawing)
