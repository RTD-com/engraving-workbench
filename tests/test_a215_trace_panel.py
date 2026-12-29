"""A-215 native mouse and review cases with generated asymmetric pixels only."""
import os
from pathlib import Path
import tempfile
import unittest
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from engraving.canvas import drawing_path
from engraving.desktop import WorkbenchWindow


class TracePanelA215Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.path = root / "pixels.png"
        img = QImage(48, 32, QImage.Format.Format_RGB32)
        img.fill(QColor("white"))
        for y in range(5, 21):
            for x in range(6, 20):
                if not (9 <= x < 15 and 10 <= y < 17):
                    img.setPixelColor(x, y, QColor("black"))
        img.setPixelColor(34, 22, QColor("red"))
        self.assertTrue(img.save(str(self.path)))
        self.window = WorkbenchWindow(root)
        self.window.show()
        self.panel = self.window.trace_panel
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.trace.close()
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, predicate):
        deadline = monotonic() + 6
        while monotonic() < deadline:
            job = self.window.trace.job
            if job is not None and predicate(job):
                return job
            if job is not None and (job.status == "failed" or job.error):
                self.fail(f"preview failed: {job.error}")
            QTest.qWait(10)
        self.fail("Timed out waiting for the requested preview")

    def load(self):
        self.window.load_trace_image(self.path, settings={
            "mode": "both", "threshold": 0,
            "calibration": {"p0_px": [0, 0], "p1_px": [10, 0], "length_mm": 10.0},
        })
        return self.wait(lambda j: j.status == "review")

    def click(self, control):
        self.assertTrue(control.isEnabled(), control.text())
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)

    def pick(self, x, y):
        wx, wy = self.window.trace.job.world((x, y))
        canvas = self.window.canvas
        QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton,
                         pos=canvas.mapFromScene(QPointF(wx, -wy)))

    def test_mouse_crop_flip_gray_keep_original_and_scale(self):
        old = self.load()
        original_bytes = self.path.read_bytes()
        self.panel.flip_x.setChecked(True)
        self.panel.image_view.setCurrentIndex(self.panel.image_view.findData("grayscale"))
        self.assertFalse(self.panel.prepare_button.isEnabled())
        self.assertEqual(self.panel.threshold.value(), 0)
        self.click(self.panel.roi_button)
        self.pick(2, 2)
        self.pick(38, 27)
        new = self.wait(lambda j: j is not old and j.status == "review")
        for actual, expected in zip(new.settings.roi, (2, 2, 39, 28)):
            self.assertAlmostEqual(actual, expected, delta=1)
        self.assertIs(new.source, old.source)
        self.assertEqual(new.calibration.to_world((12, 15)), old.calibration.to_world((12, 15)))
        self.assertEqual(new.options["mode"], "both")
        self.assertTrue(new.options["flip_x"])
        self.assertEqual(new.options["threshold"], 0)
        self.assertEqual(new.options["image_view"], "grayscale")
        self.assertIs(self.panel._source, new.display_source)
        self.panel.compare_original.setChecked(True)
        self.assertIs(self.panel._source, new.source)
        self.assertFalse(self.window.canvas._trace_paths)
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.panel.compare_original.setChecked(False)
        self.assertIs(self.panel._source, new.display_source)
        self.assertEqual(self.path.read_bytes(), original_bytes)
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)

    def test_final_geometry_has_separate_local_commit_then_undo(self):
        job = self.load()
        self.assertEqual(len(job.paths), 2)
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.panel.confirm_issues.setChecked(True)
        before = self.window.commands.guard()
        self.click(self.panel.prepare_button)
        self.wait(lambda j: j.status == "review" and j.prepared_items is not None)
        self.assertEqual(self.window.commands.guard(), before)
        expected = QPainterPath()
        for role, geometry in job.prepared_items:
            self.assertEqual(role, "body")
            expected.addPath(drawing_path(geometry))
        self.assertEqual(self.window.canvas._trace_paths[0][0], expected)
        self.panel.edit_pixels.setChecked(True)
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.panel.edit_pixels.setChecked(False)
        self.panel.confirm_issues.setChecked(True)
        self.click(self.panel.apply_button)
        self.assertEqual(self.window.trace.job.status, "applied")
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.assertEqual(self.window.commands.get_document()["entity_count"], len(job.applied["entity_ids"]))
        self.window.commands.undo(**self.window.commands.guard())
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)

    def test_dirty_parameters_require_new_preview_and_cancel_clears_overlay(self):
        job = self.load()
        names = [self.panel.mode.itemData(i) for i in range(self.panel.mode.count())]
        self.assertEqual(set(names), {"centerline", "outer", "inner", "both"})
        self.panel.threshold.setValue(-1)
        self.assertFalse(self.panel.prepare_button.isEnabled())
        self.assertFalse(self.window.canvas._trace_paths)
        self.click(self.panel.restart_button)
        self.wait(lambda j: j.id != job.id and j.status == "review")
        self.assertIsNone(self.window.trace.job.settings.threshold)
        self.click(self.panel.cancel_button)
        self.assertEqual(self.window.trace.job.status, "cancelled")
        self.assertIsNone(self.window.canvas._trace_image)
        self.assertFalse(self.window.canvas._trace_paths)
        self.assertFalse(self.panel.restart_button.isEnabled())
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)

    def test_modal_calibration_cannot_land_on_replacement_job(self):
        job = self.load()
        self.click(self.panel.calibrate_button)
        self.pick(6, 8)
        def change_job(*args, **kwargs):
            self.window.load_trace_image(self.path, settings={"threshold": 0})
            return 123., True
        with patch.object(QInputDialog, "getDouble", side_effect=change_job):
            self.pick(20, 8)
        replacement = self.wait(lambda j: j is not job and j.status == "review")
        self.assertIsNone(replacement.calibration)
        self.assertFalse(self.panel.apply_button.isEnabled())

    def test_recompute_uses_frozen_source_not_reopened_file(self):
        job = self.load()
        self.path.unlink()  # synthetic isolated file
        self.panel.flip_y.setChecked(True)
        self.panel.image_view.setCurrentIndex(self.panel.image_view.findData("binary"))
        self.click(self.panel.restart_button)
        new = self.wait(lambda j: j is not job and j.status == "review")
        self.assertIs(new.source, job.source)
        self.assertTrue(new.options["flip_y"])
        self.assertEqual(new.options["image_view"], "binary")
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)
