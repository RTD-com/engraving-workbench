import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import Polyline
from engraving.storage import read_dxf


class TraceDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = self.root / "板件线稿.png"
        image = QImage(180, 125, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.setPen(QPen(QColor("black"), 3))
        painter.drawRect(20, 20, 120, 60)
        painter.drawLine(40, 103, 100, 103)
        painter.end()
        self.assertTrue(image.save(str(self.image)))
        self.window = WorkbenchWindow(self.root)
        self.window.show()
        self.addCleanup(self.dispose_window)

    def dispose_window(self):
        trace = getattr(self.window, "trace", None)
        if trace is not None:
            trace.close()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def load(self, settings=None):
        load_image = getattr(self.window, "load_trace_image", None)
        self.assertIsNotNone(load_image, "工作台缺少图片描线入口")
        return load_image(self.image, settings=settings)

    def await_state(self, job_id, expected, *, timeout=3.0):
        deadline = monotonic() + timeout
        while True:
            state = self.window.trace.get_image_trace(job_id)
            if state["status"] == expected:
                return state
            if state["status"] in {"failed", "cancelled", "stale"}:
                self.fail(f"描线任务提前终止: {state}")
            if monotonic() >= deadline:
                self.fail(f"描线任务在 {timeout:g}s 内未进入 {expected}: {state}")
            QTest.qWait(10)

    def test_calibration_picks_follow_source_pixels_after_zoom(self):
        started = self.load()
        job_id = started["job_id"]
        self.await_state(job_id, "review")
        canvas = self.window.canvas
        canvas.zoom(1.15)
        self.window.trace_panel.pick_calibration()
        with patch.object(QInputDialog, "getDouble", return_value=(60.0, True)):
            for x in (20, 140):
                viewport = canvas.mapFromScene(QPointF(x, 20))
                QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=viewport)
        summary = self.await_state(job_id, "review")
        self.assertAlmostEqual(summary["calibration"]["mm_per_px"], 0.5, delta=0.004)
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)

    def test_layer_review_and_application_produce_an_editable_closed_outline(self):
        started = self.load({"calibration": {
            "p0_px": [20, 20], "p1_px": [140, 20], "length_mm": 60,
        }})
        job_id = started["job_id"]
        review = self.await_state(job_id, "review")
        note = next(p for p in review["paths"] if p["bbox_px"][1] > 95)
        self.window.trace.apply_image_trace(
            job_id, **self.window.commands.guard(), expected_review_revision=review["review_revision"],
            role_overrides={note["id"]: "annotation"}, confirm_issues=True,
        )
        prepared = self.await_state(job_id, "review")
        self.assertTrue(prepared["awaiting_local_confirmation"])
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)
        self.window.trace.confirm_local_trace(
            job_id, **self.window.commands.guard(), expected_review_revision=prepared["review_revision"],
            confirm_issues=True,
        )
        applied = self.await_state(job_id, "applied")
        export_path = self.root / "主体.dxf"
        self.window.commands.export_dxf(
            export_path, **self.window.commands.guard(), layer_names=[applied["applied"]["layer_names"]["body"]],
        )
        view = read_dxf(export_path, "mm", preserve_layer_state=True)
        self.assertEqual(len(view.entities), 1)
        self.assertIsInstance(view.entities[0].geometry, Polyline)
        self.assertTrue(view.entities[0].geometry.closed)
        self.window.commands.undo(**self.window.commands.guard())
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)

    def test_cancelled_job_cannot_publish_a_late_worker_result(self):
        started = self.load()
        job_id = started["job_id"]
        self.window.trace.cancel()
        QTest.qWait(50)
        self.assertEqual(self.window.trace.get_image_trace(job_id)["status"], "cancelled")
        self.assertEqual(self.window.commands.get_document()["entity_count"], 0)
        with self.assertRaises(WorkbenchError):
            self.window.trace.apply_image_trace(
                job_id, **self.window.commands.guard(), expected_review_revision=0,
            )

    def test_rejected_role_changes_preserve_the_review(self):
        started = self.load({"calibration": {
            "p0_px": [20, 20], "p1_px": [140, 20], "length_mm": 60,
        }})
        job_id = started["job_id"]
        review = self.await_state(job_id, "review")
        overrides = {path["id"]: "ignored" for path in review["paths"]}
        with self.assertRaisesRegex(WorkbenchError, "至少保留"):
            self.window.trace.apply_image_trace(
                job_id, **self.window.commands.guard(), expected_review_revision=review["review_revision"],
                role_overrides=overrides, confirm_issues=True,
            )
        self.assertEqual(self.window.trace.get_image_trace(job_id), review)

    def test_large_scan_stays_available_for_selecting_a_region(self):
        image = QImage(3000, 2700, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.setPen(QPen(QColor("black"), 3))
        painter.drawRect(20, 20, 120, 60)
        painter.end()
        self.assertTrue(image.save(str(self.image)))

        job = self.load()
        # Decoding the 8.1 MP source can take several seconds on Windows CI.
        loaded = self.await_state(job["job_id"], "loaded", timeout=15.0)
        self.assertEqual(loaded["image_size"], [3000, 2700])
        self.assertTrue(self.window.trace_panel.roi_button.isEnabled())
        self.window.trace_panel._restart(roi=(0, 0, 180, 125))
        # Windows CI can spend several seconds decoding the original 8.1 MP image.
        review = self.await_state(self.window.trace.job.id, "review", timeout=15.0)
        self.assertEqual([p["closed"] for p in review["paths"]], [True])

    def test_late_review_issues_are_paged_and_locatable(self):
        image = QImage(140, 100, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        for y in range(4, 90, 6):
            for x in range(4, 130, 6):
                image.setPixelColor(x, y, QColor("black"))
        self.assertTrue(image.save(str(self.image)))
        job = self.load()
        review = self.await_state(job["job_id"], "review")
        self.assertGreater(review["issue_count"], 150)
        page = self.window.trace.get_image_trace(job["job_id"], offset=155, limit=1)
        self.assertEqual(len(page["issues"]), 1)
        self.assertNotEqual(page["issues"][0], review["issues"][0])
        panel = self.window.trace_panel
        panel.issue_number.setValue(156)
        self.assertEqual(panel.located_issue().location_px, page["issues"][0]["location_px"])
