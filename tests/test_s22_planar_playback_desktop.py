"""Open real Qt actions and review saved, synthetic S14 planar steps."""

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

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QLineEdit, QPushButton

from engraving import toolpath_model
from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Circle
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import (
    DIALOG_TITLE, MENU_TITLE, PLANAR_DIALOG_TITLE, PLANAR_MENU_TITLE, PlaybackReview,
)
from test_s13_machining_setup import attach_existing
from test_s20_relief_process import grid_at
from test_s22_planar_playback import BASE, SAMPLE, arc_entity, configured
from test_s22_relief_playback import save as save_relief


class S22PlanarDesktopTests(unittest.TestCase):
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

    def state(self):
        c = self.c
        return (c.get_document(), c.document.drawing, c.document.selection,
                {child.name: child.read_bytes() for child in self.root.iterdir() if child.is_file()})

    def save(self, origin, name):
        c = self.c
        def xy(x, y):
            return origin[0] + x, origin[1] + y
        edge = c.create_line(xy(3., 4.), xy(7.75, 9.375), **c.guard())["entity_id"]
        ax, ay = xy(24.5, 12.)
        bx, by = xy(17.5, 12.)
        cw = c.create_polyline([(ax, ay, -1.), (bx, by)], **c.guard())["entity_id"]
        ccw = arc_entity(c, f"{name}-round", Arc(xy(13., 15.), 3.625, 317.75, 534.625))
        return edge, configured(c, [edge, cw, ccw], BASE | {"work_origin_mm": list(origin)}, name)

    def action(self, title=PLANAR_MENU_TITLE):
        menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "加工")
        return next(action for action in menu.actions() if action.text() == title)

    def open(self, planar=True):
        self.action(PLANAR_MENU_TITLE if planar else MENU_TITLE).trigger()
        self.app.processEvents()
        return next(d for d in self.window.findChildren(QDialog)
                    if d.isVisible() and d.windowTitle() == (PLANAR_DIALOG_TITLE if planar else DIALOG_TITLE))

    @staticmethod
    def control(dialog, widget, field):
        return dialog.findChild(widget, f"planarPlayback{field}")

    def choose(self, dialog, oid, spacing=SAMPLE):
        pick = self.control(dialog, QComboBox, "Operation")
        pick.setCurrentIndex(next(i for i in range(1, pick.count()) if pick.itemData(i)["operation_id"] == oid))
        for label, value in zip(("SpacingX", "SpacingY"), spacing["sample_spacing_mm"], strict=True):
            self.control(dialog, QLineEdit, label).setText(str(value))

    def assert_clear(self, review):
        self.assertIsNone(review.snapshot)
        self.assertIsNone(review.frame_index)
        self.assertIsNone(review.plot.snapshot)
        self.assertIsNone(review.point_index)
        self.assertIsNone(review.action_index)
        self.assertFalse(review.timer.isActive())
        self.assertFalse(review.frames.isEnabled())
        self.assertFalse(review.play.isEnabled())
        self.assertEqual(review.action_detail.text(), "")

    def assert_action(self, review, index):
        self.assertEqual(review.action_index, index)
        step = review.snapshot.source.steps[index]
        text = review.action_detail.text()
        self.assertIn(review.snapshot.source.operation_id, text)
        self.assertIn(f"层 {step.path_ref[0]} · 路径 {step.path_ref[1]} · 动作 {index}", text)
        self.assertNotIn("阶段", text)
        self.assertIn(f"图形 {step.entity_id}", text)
        self.assertIn(review.snapshot.source.operation.frame.frame_id, text)
        self.assertIn(", ".join(map(str, step.start)), text)
        self.assertIn(", ".join(map(str, step.end)), text)
        if step.arc is not None:
            self.assertIn("圆心工件 XYZ (mm) (" + ", ".join(map(str, step.arc.center)) + ")", text)
            self.assertIn(f"半径 {step.arc.radius} mm", text)
            self.assertIn(f"起角 {step.arc.start_angle}°", text)
            self.assertIn(f"扫角 {step.arc.sweep:+}°", text)
            self.assertIn("顺时针" if step.arc.sweep < 0 else "逆时针", text)
        else:
            self.assertNotIn("扫角", text)

    def test_normal_and_far_real_action_signed_arcs_and_mcp_share_frozen_frames(self):
        c = self.c
        _, near = self.save((0., 0.), "short-origin")
        _, far = self.save((612_000.25, -503_174.125), "long-origin")
        relief = save_relief(c, grid_at())
        state = self.state()
        dialog = self.open()
        picker = self.control(dialog, QComboBox, "Operation")
        go = self.control(dialog, QPushButton, "Prepare")
        review = self.control(dialog, PlaybackReview, "Review")
        self.assertEqual([picker.itemData(i)["operation_id"] for i in range(1, picker.count())], [near, far])
        self.assertNotIn(relief, [picker.itemText(i) for i in range(1, picker.count())])
        self.assertEqual(picker.currentIndex(), 0)
        self.assertEqual(self.control(dialog, QLineEdit, "SpacingX").text(), "")
        self.assertEqual(self.control(dialog, QLineEdit, "SpacingY").text(), "")
        self.assertIn("不代表全覆盖", self.control(dialog, QLabel, "Scope").text())
        self.assertFalse(go.isEnabled())
        self.assert_clear(review)

        def request(workspace, tool, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace),
                                               json.dumps({"tool": tool, "arguments": args}).encode())

        async def check_mcp(oid, snap, index):
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                kw = dict(operation_id=oid, spec=SAMPLE, **c.guard())
                info = (await api.call_tool("inspect_planar_playback", kw)).structured_content["result"]
                self.assertEqual(info, snap.summary())
                args = kw | dict(frame_index=index, playback_hash=info["playback_hash"], offset=11, limit=45)
                page = (await api.call_tool("read_planar_playback_frame", args)).structured_content["result"]
                self.assertEqual(page, snap.page(index, 11, 45))
                original = (await api.call_tool("inspect_toolpath_model",
                                                dict(operation_ids=[oid], **c.guard()))).structured_content["result"]
                self.assertEqual(original["model_hash"], info["source_model_hash"])

        for oid in (near, far):
            with self.subTest(operation_id=oid),                     patch.object(c, "_planar_playback_snapshot", wraps=c._planar_playback_snapshot) as core:
                self.choose(dialog, oid)
                core.assert_not_called()
                QTest.mouseClick(go, Qt.MouseButton.LeftButton)
                core.assert_called_once_with(oid, SAMPLE, **c.guard())
                snap = review.snapshot
                self.assertIsNotNone(snap)
                self.assertEqual(review.frame_index, 0)
                self.assertIn("原料顶", review.summary.text())
                last = len(snap.frames) - 1
                review.frames.setCurrentIndex(last)
                self.assertEqual(review.frames.itemText(last), f"帧 {last} · 层 {last-1}")
                self.assertIn(f"层 {last-1} · 动作", review.summary.text())
                self.assertNotIn("None", review.summary.text())
                self.assertNotIn("粗加工", review.summary.text())
                view = review.plot._view()
                a, b, d = (view.to_pixels(x, y) for x, y in ((1., 1.), (2., 1.), (1., 2.)))
                self.assertAlmostEqual(b.x()-a.x(), a.y()-d.y())
                f = snap.frames[last]
                for sign in (-1, 0, 1):
                    def corresponds(point):
                        if point.last_lowering_action_index is None:
                            return False
                        step = snap.source.steps[point.last_lowering_action_index]
                        return (step.motion == "cut" and
                                (step.arc is None if sign == 0 else step.arc is not None and sign*step.arc.sweep > 0))
                    index = next(i for i, point in enumerate(f.points) if corresponds(point))
                    picked = f.points[index]
                    iy, ix = divmod(index, len(snap.x_axis))
                    at = view.to_pixels(float(snap.x_axis[ix]), float(snap.y_axis[iy]))
                    image = review.plot.grab().toImage()
                    dpr = image.devicePixelRatio()
                    self.assertEqual(image.pixelColor(round(at.x()*dpr), round(at.y()*dpr)).name(), "#007d68")
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=at.toPoint())
                    self.assertEqual(review.point_index, index)
                    self.assert_action(review, picked.last_lowering_action_index)
                    QTest.mouseClick(review.first, Qt.MouseButton.LeftButton)
                    self.assert_action(review, picked.first_contact_action_index)
                top = view.frame.adjusted(1, 1, -1, -1).topLeft()
                QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=top.toPoint())
                self.assertIn("未采样背景", review.detail.text())
                self.assertIsNone(review.point_index)
                core.assert_called_once()
            asyncio.run(check_mcp(oid, snap, last))
        self.assertEqual(self.state(), state)

    def test_real_timer_and_all_form_resets_do_not_restore_previous_frame(self):
        c = self.c
        _, near = self.save((0., 0.), "current")
        _, far = self.save((625_100.125, -514_000.5), "other")
        other_kind = save_relief(c, grid_at())
        dialog = self.open()
        self.choose(dialog, near)
        go = self.control(dialog, QPushButton, "Prepare")
        review = self.control(dialog, PlaybackReview, "Review")
        go.click()
        self.assertEqual(review.frame_index, 0)
        review.next.click()
        self.assertEqual(review.frame_index, 1)
        review.previous.click()
        self.assertEqual(review.frame_index, 0)
        review.play.click()
        for _ in range(16):
            QTest.qWait(50)
            if review.frame_index > 0:
                break
        self.assertGreater(review.frame_index, 0)
        review.pause.click()
        current = review.frame_index
        review.timer.timeout.emit()
        self.assertEqual(review.frame_index, current)
        last = len(review.snapshot.frames) - 1
        review.frames.setCurrentIndex(last - 1)
        review.play.click()
        for _ in range(16):
            QTest.qWait(50)
            if review.frame_index == last:
                break
        self.assertEqual(review.frame_index, last)
        self.assertFalse(review.timer.isActive())

        review.previous.click()
        review.play.click()
        sx = self.control(dialog, QLineEdit, "SpacingX")
        sx.setText("bad")
        self.assert_clear(review)
        go.click()
        self.assert_clear(review)
        sx.setText("inf")
        go.click()
        self.assertIn("INVALID_PLANAR_PLAYBACK_SETUP", self.control(dialog, QLabel, "Diagnostic").text())
        self.assert_clear(review)
        sx.setText(str(SAMPLE["sample_spacing_mm"][0]))
        go.click()
        review.play.click()
        self.choose(dialog, far)
        self.assert_clear(review)
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        self.assertEqual(review.snapshot.source.operation_id, far)
        review.play.click()
        self.window.showMinimized()
        self.app.processEvents()
        self.assert_clear(review)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        review.play.click()
        dialog.hide()
        self.assert_clear(review)
        dialog.open()
        go.click()
        review.play.click()
        c.create_circle((28., 17.), 1., **c.guard())
        self.assert_clear(review)
        self.assertFalse(go.isEnabled())
        go.clicked.emit()
        self.assert_clear(review)
        new = self.open()
        self.choose(new, near)
        new_go = self.control(new, QPushButton, "Prepare")
        new_review = self.control(new, PlaybackReview, "Review")
        new_go.click()
        new_review.play.click()
        state = self.state()
        relief = self.open(planar=False)
        self.assert_clear(new_review)
        self.assertFalse(new.isVisible())
        self.assertEqual(self.state(), state)
        picker = relief.findChild(QComboBox, "reliefPlaybackOperation")
        self.assertEqual(picker.count(), 2)
        self.assertEqual(picker.itemData(1)["operation_id"], other_kind)
        replacement = self.open()
        self.choose(replacement, near)
        replacement_go = self.control(replacement, QPushButton, "Prepare")
        replacement_review = self.control(replacement, PlaybackReview, "Review")
        replacement_go.click()
        replacement_review.play.click()
        replacement.close()
        self.assert_clear(replacement_review)
        replacement_review.timer.timeout.emit()
        self.assert_clear(replacement_review)
        self.assertEqual(self.state(), state)

    def test_known_blocks_and_structured_failure_exclude_old_plot(self):
        c = self.c
        selected, oid = self.save((0., 0.), "usable")
        missing = attach_existing(c, [selected], BASE, request_id="unconfigured")
        ball = configured(c, [selected], BASE, "with-ball", kind="ball_end")
        disk = arc_entity(c, "hole-only", Circle((10., 10.), 1.))
        drill = configured(c, [disk], BASE | {"mode": "drill_points"}, "drill-only")
        rows = c.document.drawing.cam_operations
        old = configured(c, [selected], BASE, "old-metadata")
        c.document.edit(replace(c.document.drawing, cam_operations=tuple(
            replace(row, dependency_hash=None) if row.id == old else row for row in c.document.drawing.cam_operations)))
        self.assertEqual(c.document.drawing.cam_operations[:-1], rows)
        self.window.refresh()
        dialog = self.open()
        go = self.control(dialog, QPushButton, "Prepare")
        review = self.control(dialog, PlaybackReview, "Review")
        diagnostic = self.control(dialog, QLabel, "Diagnostic")
        state = self.state()
        with patch.object(c, "_planar_playback_snapshot", side_effect=AssertionError("known blocked op rebuilt")):
            for operation, code in ((missing, "TOOLPATH_SETUP_REQUIRED"), (ball, "UNSUPPORTED_PLANAR_PLAYBACK_SETUP"),
                                    (old, "UNKNOWN_OPERATION_DEPENDENCIES")):
                self.choose(dialog, operation)
                self.assertIn(code, diagnostic.text())
                self.assertFalse(go.isEnabled())
                go.clicked.emit()
                self.assert_clear(review)
        self.assertEqual(self.state(), state)
        self.choose(dialog, drill)
        go.click()
        self.assertIn("INVALID_PLANAR_PLAYBACK_PATH", dialog.findChild(QLabel, "error").text())
        self.assertIn("层 0 · 路径 0 · 动作 0", diagnostic.text())
        self.assertIn("工件 XYZ", diagnostic.text())
        self.assert_clear(review)

        self.choose(dialog, oid)
        go.click()
        review.play.click()
        model, context = c._offline_toolpath_model([oid], **c.guard())
        path, = model.operations
        at = len(path.steps) - 1
        step = path.steps[at]
        fault = replace(step, end=(*step.end[:2], -2.))
        broken = toolpath_model.Toolpath((replace(path, steps=(*path.steps[:-1], fault)),))
        with patch.object(c, "_offline_toolpath_model", return_value=(broken, context)):
            go.click()
        self.assertIn(f"层 {step.path_ref[0]} · 路径 {step.path_ref[1]} · 动作 {at}", diagnostic.text())
        self.assertIn(", ".join(map(str, fault.end)), diagnostic.text())
        self.assertIn("工件 XYZ", diagnostic.text())
        self.assertIn("INVALID_PLANAR_PLAYBACK_PATH", dialog.findChild(QLabel, "error").text())
        self.assert_clear(review)
        with patch("engraving.relief_playback.MAX_POINTS", 1):
            go.click()
        self.assertIn("RELIEF_PLAYBACK_LIMIT", diagnostic.text())
        self.assert_clear(review)
        self.assertEqual(state, self.state())
        dialog.close()
        c.cam_set_enabled(oid, False, **c.guard())
        dialog = self.open()
        self.choose(dialog, oid)
        self.assertFalse(self.control(dialog, QPushButton, "Prepare").isEnabled())
        self.assertIn("已停用", self.control(dialog, QLabel, "Diagnostic").text())
        dialog.close()
        c.cam_set_enabled(oid, True, **c.guard())
        c.document.edit(replace(c.document.drawing, entities=tuple(
            row for row in c.document.drawing.entities if row.id != selected)))
        self.window.refresh()
        dialog = self.open()
        self.choose(dialog, oid)
        self.assertFalse(self.control(dialog, QPushButton, "Prepare").isEnabled())
        diagnostic = self.control(dialog, QLabel, "Diagnostic").text()
        self.assertIn("已过期", diagnostic)
        self.assertIn("原图形缺失", diagnostic)
        self.assertEqual(list(self.root.iterdir()), [])
