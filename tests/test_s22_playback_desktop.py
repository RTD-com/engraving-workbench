"""Actual offscreen Qt S22 playback, framed source links and cancellation."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import DIALOG_TITLE, MENU_TITLE, PlaybackReview
from test_s20_relief_process import grid_at, specification
from test_s21_saved_relief import bumped

SPACING = {"sample_spacing_mm": [.92, .87]}


class S22PlaybackDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands

    def install(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))
        self.window.refresh()

    def save(self, grid, spec, request):
        draft = self.c.preview_relief_process(grid.id, spec, **self.c.guard(), limit=1)
        return self.c.cam_commit_relief_process(grid.id, spec, **self.c.guard(), plan_hash=draft["plan_hash"],
                                                request_id=request)["operation_id"]

    def action(self, name=MENU_TITLE):
        return next(action for action in self.window.actions() if action.text() == name)

    def open(self):
        self.action().trigger()
        self.app.processEvents()
        return next(dialog for dialog in self.window.findChildren(QDialog)
                    if dialog.isVisible() and dialog.windowTitle() == DIALOG_TITLE)

    @staticmethod
    def control(dialog, widget, field):
        return dialog.findChild(widget, f"reliefPlayback{field}")

    def text(self, dialog, field):
        return self.control(dialog, QLabel, field).text()

    def button(self, dialog, label):
        return self.control(dialog, QPushButton, label)

    def review(self, dialog):
        return self.control(dialog, PlaybackReview, "Review")

    def choose(self, dialog, oid, spec=SPACING):
        picker = self.control(dialog, QComboBox, "Operation")
        picker.setCurrentIndex(next(i for i in range(1, picker.count())
                                    if picker.itemData(i)["operation_id"] == oid))
        for field, value in zip(("SpacingX", "SpacingY"), spec["sample_spacing_mm"], strict=True):
            self.control(dialog, QLineEdit, field).setText(str(value))

    def state(self):
        c = self.c
        return c.get_document(), c.document.drawing, c.document.selection, {
            item.name: item.read_bytes() for item in self.root.iterdir() if item.is_file()}

    @staticmethod
    def center_of(review, index):
        iy, ix = divmod(index, len(review.snapshot.x_axis))
        return review.plot._view().to_pixels(float(review.snapshot.x_axis[ix]), float(review.snapshot.y_axis[iy]))

    def click_background(self, review):
        frame = review.plot._view().frame
        top_left = QPointF(frame.left() + 1., frame.top() + 1.)
        QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=top_left.toPoint())

    def assert_clear(self, review):
        self.assertIsNone(review.snapshot)
        self.assertIsNone(review.plot.snapshot)
        self.assertIsNone(review.frame_index)
        self.assertIsNone(review.action_index)
        self.assertIsNone(review.point_index)
        self.assertFalse(review.timer.isActive())
        self.assertFalse(review.play.isEnabled())
        self.assertFalse(review.frames.isEnabled())
        self.assertEqual(review.action_detail.text(), "")

    def test_mcp_parity_equal_point_projection_and_actual_action_links_in_two_frames(self):
        shift = (640_000.125, -583_020.25)
        normal, translated = grid_at(), replace(grid_at(shift), id="far-grid")
        self.install(normal, translated)
        a = self.save(normal, specification(), "near-playback")
        b = self.save(translated, specification(shift), "far-playback")
        before = self.state()
        dialog = self.open()
        review = self.review(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())

        def request(workspace, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def same_frame(oid, snapshot, index):
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                app = make_server(self.root)
                args = dict(operation_id=oid, spec=SPACING, **self.c.guard())
                summary = (await app.call_tool("inspect_relief_playback", args)).structured_content["result"]
                self.assertEqual(summary, snapshot.summary())
                page_args = args | {"frame_index": index, "playback_hash": summary["playback_hash"], "limit": 40}
                page = (await app.call_tool("read_relief_playback_frame", page_args)).structured_content["result"]
                self.assertEqual(page, snapshot.page(index, 0, 40))

        for oid in (a, b):
            with self.subTest(operation=oid):
                self.choose(dialog, oid)
                with patch.object(self.c, "_relief_playback_snapshot", wraps=self.c._relief_playback_snapshot) as core:
                    QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
                    core.assert_called_once_with(oid, SPACING, **self.c.guard())
                    snapshot = review.snapshot
                    self.assertIsNotNone(snapshot)
                    self.assertEqual(review.frame_index, 0)
                    self.assertIn("原料顶", review.summary.text())
                    f = len(snapshot.frames) - 1
                    review.frames.setCurrentIndex(f)
                    frame = snapshot.frames[f]
                    view = review.plot._view()
                    p = view.to_pixels(-1., 1.)
                    r = view.to_pixels(0., 1.)
                    u = view.to_pixels(-1., 2.)
                    self.assertAlmostEqual(r.x() - p.x(), p.y() - u.y())
                    index = next(i for i, item in enumerate(frame.points) if item.z_mm < 0 and
                                 item.first_contact_action_index != item.last_lowering_action_index)
                    point = frame.points[index]
                    at = self.center_of(review, index)
                    image = review.plot.grab().toImage()
                    dpr = image.devicePixelRatio()
                    center_color = image.pixelColor(round(at.x() * dpr), round(at.y() * dpr)).name()
                    self.assertEqual(center_color, "#007d68")
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=at.toPoint())
                    self.assertEqual(review.point_index, index)
                    self.assertIn(str(point.z_mm), review.detail.text())
                    self.check_action(review, point.last_lowering_action_index)
                    QTest.mouseClick(review.first, Qt.MouseButton.LeftButton)
                    self.check_action(review, point.first_contact_action_index)
                    self.click_background(review)
                    self.assertIsNone(review.point_index)
                    self.assertIsNone(review.action_index)
                    self.assertIn("未采样背景", review.detail.text())
                    self.assertEqual(review.action_detail.text(), "")
                    self.assertEqual(core.call_count, 1)
                asyncio.run(same_frame(oid, snapshot, f))
        self.assertEqual(self.state(), before)
        self.assertEqual(list(self.root.iterdir()), [])

    def check_action(self, review, index):
        self.assertEqual(review.action_index, index)
        action = review.snapshot.source.steps[index]
        self.assertIn(review.snapshot.source.operation_id, review.action_detail.text())
        self.assertIn(action.stage.stage_id, review.action_detail.text())
        self.assertIn(f"层 {action.layer_index}", review.action_detail.text())
        self.assertIn(f"动作 {index}", review.action_detail.text())
        self.assertIn(", ".join(map(str, action.line.start_mm)), review.action_detail.text())
        self.assertIn(", ".join(map(str, action.line.end_mm)), review.action_detail.text())

    def test_qtimer_previous_next_play_pause_tail_and_invalidation_do_not_resurrect(self):
        grid = grid_at()
        self.install(grid)
        oid = self.save(grid, specification(), "one")
        dlg = self.open()
        self.choose(dlg, oid)
        review = self.review(dlg)
        go = self.button(dlg, "Prepare")
        go.click()
        self.assertEqual(review.frame_index, 0)
        review.next.click()
        self.assertEqual(review.frame_index, 1)
        review.previous.click()
        self.assertEqual(review.frame_index, 0)
        review.play.click()
        self.assertTrue(review.pause.isEnabled())
        # Wait through the real Qt event loop rather than just firing the slot.
        for _ in range(12):
            QTest.qWait(50)
            if review.frame_index > 0:
                break
        self.assertGreater(review.frame_index, 0)
        review.pause.click()
        prior = review.frame_index
        review.timer.timeout.emit()
        self.assertEqual(review.frame_index, prior)
        review.frames.setCurrentIndex(len(review.snapshot.frames) - 2)
        review.play.click()
        last = len(review.snapshot.frames) - 1
        for _ in range(12):
            QTest.qWait(50)
            if review.frame_index == last:
                break
        self.assertEqual(review.frame_index, last)
        self.assertFalse(review.timer.isActive())
        self.assertFalse(review.play.isEnabled())

        review.previous.click()
        review.play.click()
        self.control(dlg, QLineEdit, "SpacingX").setText("1.02")
        self.assert_clear(review)
        self.control(dlg, QLineEdit, "SpacingX").setText(str(SPACING["sample_spacing_mm"][0]))
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        review.play.click()
        self.window.showMinimized()
        self.app.processEvents()
        self.assert_clear(review)
        self.window.showNormal()
        dlg.showNormal()
        self.app.processEvents()
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        review.play.click()
        dlg.hide()
        self.assert_clear(review)
        dlg.open()
        go.click()
        review.play.click()
        self.c.create_circle((20, 17), 2, **self.c.guard())
        self.assert_clear(review)
        self.assertFalse(go.isEnabled())
        go.click()
        self.assert_clear(review)

        other = self.open()
        self.choose(other, oid)
        self.button(other, "Prepare").click()
        review = self.review(other)
        review.play.click()
        self.action("连续多段线").trigger()
        self.assert_clear(review)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_known_blocks_unknown_budget_and_structured_invalid_source_retire_existing_result(self):
        grid = grid_at()
        self.install(grid)
        oid = self.save(grid, specification(), "saved")
        dlg = self.open()
        self.choose(dlg, oid)
        go, review = self.button(dlg, "Prepare"), self.review(dlg)
        go.click()
        original = review.snapshot.source
        idx = len(original.steps) - 1
        step = original.steps[idx]
        invalid_step = replace(step, line=replace(step.line, end_mm=(*step.line.end_mm[:2], -2.)))
        broken = replace(original, preview=replace(original.preview, steps=(*original.steps[:-1], invalid_step)))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=broken):
            go.click()
        self.assert_clear(review)
        diag = self.text(dlg, "Diagnostic")
        self.assertIn(oid, diag)
        self.assertIn(step.stage.stage_id, diag)
        self.assertIn(f"动作 {idx}", diag)
        self.assertIn("工件 XYZ", diag)
        self.assertIn("-2.0", diag)
        self.assertIn("INVALID_RELIEF_PLAYBACK_PATH", dlg.findChild(QLabel, "error").text())
        with patch("engraving.relief_playback.MAX_POINTS", 1):
            go.click()
        self.assert_clear(review)
        self.assertIn("RELIEF_PLAYBACK_LIMIT", self.text(dlg, "Diagnostic"))
        dlg.close()

        self.c.cam_set_enabled(oid, False, **self.c.guard())
        with patch.object(self.c, "_relief_playback_snapshot", side_effect=AssertionError("blocked op rebuilt")):
            dlg = self.open()
            self.choose(dlg, oid)
            self.assertIn("已停用", self.text(dlg, "Diagnostic"))
            self.assertFalse(self.button(dlg, "Prepare").isEnabled())
            self.assert_clear(self.review(dlg))
            dlg.close()
            self.c.cam_set_enabled(oid, True, **self.c.guard())
            self.install(bumped(grid))
            dlg = self.open()
            self.choose(dlg, oid)
            self.assertIn("已过期", self.text(dlg, "Diagnostic"))
            self.assertFalse(self.button(dlg, "Prepare").isEnabled())
            self.assert_clear(self.review(dlg))
            dlg.close()
            self.install()
            dlg = self.open()
            self.choose(dlg, oid)
            self.assertIn("原高度网格缺失", self.text(dlg, "Diagnostic"))
            self.assertFalse(self.button(dlg, "Prepare").isEnabled())
            self.assert_clear(self.review(dlg))
        self.assertEqual(list(self.root.iterdir()), [])
