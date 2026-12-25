"""Real menu, clipped point colors, closed-cutout hit testing and immutable MCP parity."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit

from engraving.document import LReliefOperation
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_playback import PointState
from test_s19_relief_l_boundary import _VALUES, heights
from test_s20_relief_l_process import spec as recipe
from test_s20_relief_process import grid_at, specification
from test_s22_l_relief_playback import _CORNER, _FAR, _MIRRORED, _SPACING
import test_s22_playback_desktop as qt

_INSPECT = "inspect_relief_playback_l_boundary"
_READ = "read_relief_playback_l_boundary_frame"


class S22LPlaybackDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    source = qt.S22PlaybackDesktopTests
    setUp = source.setUp
    install = source.install
    save = source.save
    action = source.action
    open = source.open
    control = staticmethod(source.control)
    text = source.text
    button = source.button
    review = source.review
    choose = source.choose
    state = source.state
    center_of = staticmethod(source.center_of)
    assert_clear = source.assert_clear
    check_action = source.check_action

    def create_l(self, grid, settings, corner, request):
        args = grid.id, settings, corner
        source = self.c.preview_relief_process_l_boundary(*args, **self.c.guard(), limit=1)
        return self.c.cam_commit_relief_process_l_boundary(*args, **self.c.guard(), plan_hash=source["plan_hash"],
                                                           request_id=request)["operation_id"]

    def via_mcp(self, tool, **args):
        def request(workspace, name, values):
            wire = json.dumps({"tool": name, "arguments": values}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request) as dispatched:
                server = make_server(self.root)
                reply = await server.call_tool(tool, args)
                dispatched.assert_called_once()
                return reply.structured_content["result"]
        return asyncio.run(go())

    def prepare(self, dialog, oid, spacing=_SPACING):
        self.choose(dialog, oid, spacing)
        QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
        self.assertEqual(self.text(dialog, "Diagnostic"), "")
        self.assertEqual(dialog.findChild(QLabel, "error").text(), "")
        review = self.review(dialog)
        self.assertIsNotNone(review.snapshot)
        self.assertEqual(review.frame_index, 0)
        return review

    @staticmethod
    def color_at(plot, pos):
        image = plot.grab().toImage()
        scale = image.devicePixelRatio()
        return image.pixelColor(round(pos.x()*scale), round(pos.y()*scale)).name()

    def test_mixed_operation_menu_v12_reopen_true_l_samples_and_boundary_mask_mcp_parity(self):
        near = heights()
        far = replace(heights(anchor=_FAR), id="second-L-grid")
        rect = grid_at()
        self.install(near, far, rect)
        first = self.create_l(near, recipe(), _CORNER, "near-L")
        second = self.create_l(far, recipe(_FAR), _MIRRORED, "far-L")
        legacy = self.save(rect, specification(), "third-rectangle")
        path = self.root / "desktop-playback.cad.json"
        self.via_mcp("save_project_as", path=path.name, **self.c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 12)
        self.via_mcp("open_project", path=path.name, **self.c.guard())
        selected = self.c.create_line((20, 34), (21, 37), **self.c.guard())["entity_id"]
        self.c.select_entities([selected])
        before = self.state()
        dialog = self.open()
        picker = self.control(dialog, QComboBox, "Operation")
        self.assertIsNone(picker.currentData())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertEqual(picker.count(), 4)
        self.assertIn("L 形浮雕", picker.itemText(1))
        self.assertIn("L 形浮雕", picker.itemText(2))
        self.assertNotIn("L 形浮雕", picker.itemText(3))
        for oid, corner in ((first, _CORNER), (second, _MIRRORED)):
            with self.subTest(oid=oid):
                with patch.object(self.c, "_relief_playback_l_boundary_snapshot",
                                  wraps=self.c._relief_playback_l_boundary_snapshot) as core:
                    review = self.prepare(dialog, oid)
                    frozen = review.snapshot
                    core.assert_called_once_with(oid, _SPACING, **self.c.guard())
                    self.assertEqual(frozen.corner, tuple(corner))
                    frame_zero = frozen.page(0, 0, 100)
                    view = review.plot._view()
                    x, y = view.to_pixels(0, 0), view.to_pixels(1, 1)
                    self.assertAlmostEqual(y.x() - x.x(), x.y() - y.y())
                    self.assertIn("闭缺角未评估", review.summary.text())
                    self.assertIn(frozen.playback_hash, review.summary.toolTip())
                    self.assertIn(frozen.source.plan_hash, review.summary.toolTip())

                    mask_index = next(p["index"] for p in frame_zero["samples"] if p["xy_mm"] == [5.25, 3.0])
                    self.assertEqual(frame_zero["samples"][mask_index]["status"], "excluded_cutout")
                    closed = next(p for p in frame_zero["samples"] if p["status"] == "excluded_cutout"
                                  and corner[0] < p["xy_mm"][0] < corner[2] and corner[1] < p["xy_mm"][1] < corner[3])
                    uncut = next(p for p in frame_zero["samples"] if p["status"] == "unreached")
                    self.assertEqual(self.color_at(review.plot, self.center_of(review, closed["index"])), "#e9edf0")
                    self.assertEqual(self.color_at(review.plot, self.center_of(review, uncut["index"])), "#637586")
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=self.center_of(review, uncut["index"]).toPoint())
                    self.assertEqual(review.point_index, uncut["index"])
                    self.assertIn("未到达", review.detail.text())
                    self.assertIn("0.0", review.detail.text())
                    self.assertFalse(review.first.isEnabled())
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=self.center_of(review, mask_index).toPoint())
                    self.assertIn("闭缺角未评估", review.detail.text())
                    self.assertNotIn("XYZ", review.detail.text())
                    self.assertNotIn("未到达", review.detail.text())
                    self.assertIsNone(review.plot.selected_index)
                    self.assertIsNone(review.point_index)
                    self.assertFalse(review.first.isEnabled())
                    self.assertFalse(review.last.isEnabled())
                    self.assertEqual(review.action_detail.text(), "")
                    empty = QPointF(view.frame.left()+2., view.frame.bottom()-2.)
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=empty.toPoint())
                    self.assertIn("未采样背景", review.detail.text())
                    frame_index = len(frozen.frames) - 1
                    review.frames.setCurrentIndex(frame_index)
                    last = frozen.page(frame_index, 0, 100)
                    lowered = next(p for p in last["samples"] if p["status"] == "lowered"
                                   and p["first_contact_action_index"] != p["last_lowering_action_index"])
                    at = self.center_of(review, lowered["index"])
                    self.assertEqual(self.color_at(review.plot, at), "#007d68")
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=at.toPoint())
                    self.assertEqual(review.point_index, lowered["index"])
                    self.assertIn(str(lowered["z_mm"]), review.detail.text())
                    self.check_action(review, lowered["last_lowering_action_index"])
                    review.first.click()
                    self.check_action(review, lowered["first_contact_action_index"])
                    QTest.mouseClick(review.plot, Qt.MouseButton.LeftButton, pos=self.center_of(review, closed["index"]).toPoint())
                    self.assertIsNone(review.action_index)
                    self.assertEqual(review.action_detail.text(), "")
                    core.assert_called_once()
                args = {"operation_id": oid, "spec": _SPACING, **self.c.guard()}
                summary = self.via_mcp(_INSPECT, **args)
                self.assertEqual(summary, frozen.summary())
                self.assertEqual(self.via_mcp(_READ, **args, frame_index=frame_index,
                                              playback_hash=summary["playback_hash"], limit=100), last)
        review = self.prepare(dialog, legacy)
        expected = self.via_mcp("inspect_relief_playback", operation_id=legacy, spec=_SPACING, **self.c.guard())
        self.assertEqual(review.snapshot.summary(), expected)
        self.assertNotIn("闭缺角", review.legend.text())
        self.assertNotIn("L 形工件", review.summary.text())
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas._cam_paths, ())

    def test_wrong_scope_mask_digest_and_hidden_or_aba_late_result_cannot_become_visible(self):
        grid = heights()
        self.install(grid)
        first = self.create_l(grid, recipe(), _CORNER, "first")
        second = self.create_l(grid, recipe(), _MIRRORED, "second")
        dialog = self.open()
        review = self.prepare(dialog, first)
        expected = review.snapshot
        foreign = self.c._relief_playback_l_boundary_snapshot(second, _SPACING, **self.c.guard())
        go = self.button(dialog, "Prepare")
        frame = expected.frames[0]
        masked = next(i for i, p in enumerate(frame.points) if not isinstance(p, PointState))
        forged = replace(frame, points=frame.points[:masked]+(PointState(),)+frame.points[masked+1:])
        actual = next(i for i, p in enumerate(frame.points) if isinstance(p, PointState))
        null = replace(frame, points=frame.points[:actual]+(PointState(z_mm=None),)+frame.points[actual+1:])
        for wrong in (foreign, replace(expected, playback_hash="0"*64), replace(expected, sample_state_sha256="f"*64),
                      replace(expected, frames=(forged, *expected.frames[1:])),
                      replace(expected, frames=(null, *expected.frames[1:]))):
            with patch.object(self.c, "_relief_playback_l_boundary_snapshot", return_value=wrong):
                go.click()
            self.assert_clear(review)
            self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Diagnostic"))
        before = self.state()

        def restore_inputs():
            x = self.control(dialog, QLineEdit, "SpacingX")
            x.setText("1.7")
            x.setText(str(_SPACING["sample_spacing_mm"][0]))

        def restore_operation():
            self.choose(dialog, second)
            self.choose(dialog, first)

        def restore_visibility():
            dialog.hide()
            dialog.open()
            self.app.processEvents()

        def restore_window():
            self.window.showMinimized()
            self.app.processEvents()
            self.window.showNormal()
            dialog.showNormal()
            self.app.processEvents()

        for interrupt in (restore_inputs, restore_operation, restore_visibility, restore_window):
            with self.subTest(event=interrupt.__name__):
                def callback(*_args, **_kwargs):
                    go.clicked.emit()  # A reentrant click may not launch a second solver.
                    interrupt()
                    return expected
                with patch.object(self.c, "_relief_playback_l_boundary_snapshot", side_effect=callback) as once:
                    go.click()
                    once.assert_called_once()
                self.assert_clear(review)
                review.timer.timeout.emit()
                self.assert_clear(review)
                self.prepare(dialog, first)
                self.assertEqual(review.snapshot.playback_hash, expected.playback_hash)
        self.assertEqual(self.state(), before)

        review.play.click()
        self.assertTrue(review.timer.isActive())
        for _ in range(12):
            QTest.qWait(50)
            if review.frame_index > 0:
                break
        self.assertGreater(review.frame_index, 0)
        previous = review.frame_index
        review.pause.click()
        review.timer.timeout.emit()
        self.assertEqual(review.frame_index, previous)
        a = self.c.create_line((9, 17), (10, 24), **self.c.guard())["entity_id"]
        self.assert_clear(review)
        self.assertFalse(go.isEnabled())
        go.clicked.emit()
        self.assert_clear(review)
        dialog.reject()

        dialog = self.open()
        review = self.prepare(dialog, first)
        expected = review.snapshot
        go = self.button(dialog, "Prepare")
        def selection_aba(*_args, **_kwargs):
            self.c.select_entities([a])
            self.c.select_entities([])
            return expected
        with patch.object(self.c, "_relief_playback_l_boundary_snapshot", side_effect=selection_aba):
            go.click()
        self.assert_clear(review)
        self.assertFalse(go.isEnabled())
        review.timer.timeout.emit()
        self.assert_clear(review)
        self.action("连续多段线").trigger()
        self.assert_clear(review)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_structured_late_failure_budget_disabled_missing_and_all_excluded(self):
        grid = heights()
        self.install(grid)
        oid = self.create_l(grid, recipe(), _CORNER, "late-gates")
        dialog = self.open()
        review = self.prepare(dialog, oid)
        saved = review.snapshot.source
        self.assertIs(type(self.c.document.drawing.cam_operations[0]), LReliefOperation)
        late = len(saved.steps)-1
        bad_line = replace(saved.steps[late].line, end_mm=(*saved.steps[late].line.end_mm[:2], -1.25))
        bad = replace(saved, preview=replace(saved.preview, steps=(*saved.steps[:-1], replace(saved.steps[-1], line=bad_line))))
        go = self.button(dialog, "Prepare")
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=bad):
            go.click()
        self.assert_clear(review)
        diag = self.text(dialog, "Diagnostic")
        self.assertIn(oid, diag)
        self.assertIn(f"动作 {late}", diag)
        self.assertIn("-1.25", diag)
        self.assertIn("未生成任何帧", dialog.findChild(QLabel, "error").text())
        with patch("engraving.relief_playback.MAX_POINTS", 1):
            go.click()
        self.assert_clear(review)
        self.assertIn("RELIEF_PLAYBACK_LIMIT", self.text(dialog, "Diagnostic"))
        review = self.prepare(dialog, oid, {"sample_spacing_mm": [20, 20]})
        self.assertIn("无已评估样点", review.summary.text())
        self.assertNotIn("None", review.summary.text())
        self.assertNotIn(self.color_at(review.plot, self.center_of(review, 0)), ("#637586", "#cc780c", "#007d68"))
        dialog.reject()
        self.c.cam_set_enabled(oid, False, **self.c.guard())
        with patch.object(self.c, "_relief_playback_l_boundary_snapshot", side_effect=AssertionError("not an eligible source")):
            old = self.open()
            self.choose(old, oid, _SPACING)
            self.assertIn("已停用", self.text(old, "Diagnostic"))
            self.assertFalse(self.button(old, "Prepare").isEnabled())
            old.reject()
            self.c.cam_set_enabled(oid, True, **self.c.guard())
            self.install(heights(values=(*_VALUES[:-1], 7.0)))
            old = self.open()
            self.choose(old, oid, _SPACING)
            self.assertIn("已过期", self.text(old, "Diagnostic"))
            self.assertFalse(self.button(old, "Prepare").isEnabled())
            old.reject()
            self.install()
            old = self.open()
            self.choose(old, oid, _SPACING)
            self.assertIn("原高度网格缺失", self.text(old, "Diagnostic"))
            self.assertFalse(self.button(old, "Prepare").isEnabled())
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
