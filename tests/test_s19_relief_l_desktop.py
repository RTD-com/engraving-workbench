"""Actual residual QAction, registered S19 MCP and frozen work-coordinate rendering."""

import asyncio
from dataclasses import replace
import json
from math import hypot
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QWidget

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s19_relief_l_boundary as core
import test_s19_residual_desktop as legacy

_COORDS = ("CutoutLeft", "CutoutBottom", "CutoutRight", "CutoutTop")
_COLORS = ((.05, "#376aae"), (.25, "#14806c"), (1., "#aa690c"), (float("inf"), "#a33547"))


class S19ReliefLDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        legacy.S19ResidualDesktopTests.setUpClass()
        cls.app = legacy.S19ResidualDesktopTests.app

    setUp = legacy.S19ResidualDesktopTests.setUp
    tear_down_window = legacy.S19ResidualDesktopTests.tear_down_window
    install = legacy.S19ResidualDesktopTests.install
    action = legacy.S19ResidualDesktopTests.action
    open = legacy.S19ResidualDesktopTests.open
    populate = legacy.S19ResidualDesktopTests.populate
    entry = staticmethod(legacy.S19ResidualDesktopTests.entry)
    plot = staticmethod(legacy.S19ResidualDesktopTests.plot)
    preview = staticmethod(legacy.S19ResidualDesktopTests.preview)
    label = staticmethod(legacy.S19ResidualDesktopTests.label)

    def state(self):
        doc = self.window.commands.document
        return (legacy.S19ResidualDesktopTests.document_state(self), doc.selection_epoch, doc._index, tuple(doc._history),
                {p.name: p.read_bytes() for p in self.root.iterdir()})

    def mode(self, dialog):
        return dialog.findChild(QComboBox, "reliefFinishingBoundaryMode")

    def select_l(self, dialog):
        mode = self.mode(dialog)
        mode.setCurrentIndex(mode.findData("orthogonal_l"))

    def fill_corner(self, dialog, values):
        for field, value in zip(_COORDS, values, strict=True):
            self.entry(dialog, field).setText(str(value))

    def click(self, dialog):
        QTest.mouseClick(self.preview(dialog), Qt.MouseButton.LeftButton)

    def read_mcp(self, args):
        def request(workspace, tool, values):
            data = json.dumps({"tool": tool, "arguments": values}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.window.commands, workspace=workspace), data)

        async def compare():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                mcp = make_server(self.root)
                all_pages = []
                values = dict(args, limit=40)
                while True:
                    answer = await mcp.call_tool(core._TOOL, values)
                    self.assertTrue(answer.structured_content["ok"], str(answer.structured_content))
                    page = answer.structured_content["result"]
                    all_pages.append(page)
                    if page["next_offset"] is None:
                        return all_pages
                    values |= {"offset": page["next_offset"], "plan_hash": page["plan_hash"]}
        return asyncio.run(compare())

    def compare_plot(self, dialog, corner, pages):
        # Zoom the actual form enough to separate the corner's at-most one-pixel anti-aliasing fringe.
        dialog.resize(940, 840)
        self.app.processEvents()
        plot, expected = self.plot(dialog), pages[0]
        snap, view = plot.snapshot, plot._view()
        self.assertIsNotNone(snap)
        for page in pages:
            self.assertEqual(snap.page(page["offset"], 40), page)
        self.assertTrue(expected["both_outer_arms_scanned"])
        self.assertFalse(expected["machine_ready"] or expected["residual"]["coverage_verified"])
        summary = dialog.findChild(QLabel, "reliefFinishingSummary")
        self.assertIn(expected["boundary_id"], summary.toolTip())
        self.assertIn(expected["plan_hash"], summary.toolTip())
        self.assertIn("两条原臂", summary.text())
        self.app.processEvents()
        pix = plot.grab().toImage()
        dpr = pix.devicePixelRatio()

        def pixel_at(x, y):
            px = view.to_pixels(x, y)
            return pix.pixelColor(round(px.x()*dpr), round(px.y()*dpr)).name()

        p, q, r = [view.to_pixels(*point) for point in ((0, 0), (1, 0), (0, 1))]
        self.assertAlmostEqual(r.y()-p.y(), p.x()-q.x())
        left, bottom, right, top = core._RIM
        a, b, c, d = corner
        self.assertEqual(pixel_at((a+c)/2, (b+d)/2), "#f6f8fa")
        neutral = (left+.11, bottom+.11) if (a, b) != (left, bottom) else (right-.11, top-.11)
        self.assertEqual(pixel_at(*neutral), "#e9edf0")
        cuts = [step for page in pages for step in page["steps"] if step["motion"] == "cut"]
        self.assertEqual(len(plot._cuts), len(cuts))
        self.assertTrue(any(step["start_mm"][2] != step["end_mm"][2] for step in cuts))

        # Verify all colors against the actual frozen S19 capsules, not against a rendered-area approximation.
        def dist_to_line(x, y, step):
            start, end = step["start_mm"], step["end_mm"]
            lo, hi = sorted((start[0], end[0]))
            return hypot(x-max(lo, min(hi,x)), y-start[1])

        samples, bands = 0, set()
        radius = expected["parameters"]["tool"]["diameter_mm"]/2
        for i in range(19):
            for j in range(13):
                x, y = left+(i+.43)*(right-left)/19, bottom+(j+.31)*(top-bottom)/13
                if a <= x <= c and b <= y <= d:
                    continue
                distances = [(dist_to_line(x,y, step), step) for step in cuts]
                # Stay away from antialiased edges/outline. Do not compare uncertain screen samples.
                guard = 2 / view.scale
                if min(abs(x-k) for k in (left, right, a, c)) < guard or min(abs(y-k) for k in (bottom, top, b, d)) < guard:
                    continue
                if any(abs(delta-radius) < guard for delta, _ in distances):
                    continue
                covered = [step for delta, step in distances if delta <= radius]
                if covered:
                    bound = max(step["residual_upper_mm"] for step in covered)
                    color = next(color for limit, color in _COLORS if bound <= limit)
                    self.assertEqual(pixel_at(x, y), color)
                    bands.add(color)
                    samples += 1
                else:
                    self.assertEqual(pixel_at(x, y), "#e9edf0")
        self.assertGreater(samples, 15)
        self.assertGreaterEqual(len(bands), 2)
        varying = next(step for step in cuts if step["start_mm"][2] != step["end_mm"][2])
        x, y, _ = varying["start_mm"]
        q = view.to_pixels((x+varying["end_mm"][0])/2, y).toPoint()
        QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=q)
        mx, my = view.from_pixels(QPointF(q))
        actual = max((step for step in cuts if dist_to_line(mx, my, step) <= radius),
                     key=lambda s: (s["residual_upper_mm"], s["index"]))
        detail = self.label(dialog, "reliefFinishingDetail")
        self.assertIn(f"动作 {actual['index']+1}", detail)
        self.assertIn(", ".join(map(str, actual["start_mm"])), detail)
        self.assertIn(", ".join(map(str, actual["end_mm"])), detail)
        QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=view.to_pixels((a+c)/2, (b+d)/2).toPoint())
        self.assertIn("缺角不在声明的 L 加工域内，未评估", self.label(dialog, "reliefFinishingDetail"))
        QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=view.to_pixels(*neutral).toPoint())
        self.assertIn("未评估区", self.label(dialog, "reliefFinishingDetail"))

    def test_actual_qt_mcp_near_far_same_frozen_steps_with_unassessed_cutout(self):
        for anchor, direction in (((0., 0.), (False, False)), ((621_411.25, -551_647.375), (True, True))):
            with self.subTest(anchor=anchor, direction=direction):
                values = list(core._VALUES)
                if direction == (True, True):
                    values[6*core._NX+8] = 10.625  # A second summit remains in the far L, not in its omitted corner.
                grid = core.heights(anchor=anchor, values=values)
                self.install(grid)
                c = self.window.commands
                spec, corner = core.setup(anchor=anchor), core.box_for(*direction)
                before, transform = self.state(), self.window.canvas.transform()
                dialog = self.open()
                self.assertEqual(self.mode(dialog).currentData(), "rectangle")
                box = dialog.findChild(QWidget, "reliefFinishingCutoutFields")
                self.assertTrue(box.isHidden())
                self.select_l(dialog)
                self.assertTrue(box.isVisible())
                self.assertTrue(all(not self.entry(dialog, field).text() for field in _COORDS))
                self.populate(dialog, grid, spec)
                actual = c._relief_finishing_l_snapshot

                def only_once(*args, **kwargs):
                    self.preview(dialog).clicked.emit()
                    return actual(*args, **kwargs)

                with patch.object(c, "_relief_finishing_l_snapshot", side_effect=only_once) as solver:
                    self.click(dialog)
                    solver.assert_not_called()
                    self.assertIn("缺角左界", self.label(dialog, "error"))
                    self.fill_corner(dialog, corner)
                    self.assertIsNone(self.plot(dialog).snapshot)
                    solver.assert_not_called()
                    self.click(dialog)
                    solver.assert_called_once_with(grid.id, spec, corner, **c.guard())
                pages = self.read_mcp({"grid_id": grid.id, "spec": spec, "corner_cutout_work_mm": corner, **c.guard()})
                self.compare_plot(dialog, corner, pages)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.window.canvas.transform(), transform)
                self.assertEqual(self.window.canvas._cam_paths, ())
                dialog.reject()
                self.assertIsNone(self.plot(dialog).snapshot)

    def test_toggle_mismatch_bad_corner_bad_late_peak_and_rectangular_mode_never_leave_ghosts(self):
        source = core.heights()
        values = list(core._VALUES)
        values[7*core._NX+1] = 18.  # Invalid last arm, not the first row.
        bad = replace(core.heights(values=values), id="bad-late-arm")
        self.install(source, bad)
        c = self.window.commands
        spec, corner = core.setup(), core.box_for(False, False)
        before = self.state()
        dialog = self.open()
        plot = self.plot(dialog)
        self.populate(dialog, source, spec)
        self.select_l(dialog)
        self.fill_corner(dialog, corner)
        self.click(dialog)
        good = plot.snapshot
        self.assertIsNotNone(good)
        for wrong in (replace(good, boundary_id="l-corner:"+"a"*64), replace(good, plan_hash="b"*64),
                      replace(good, steps=good.steps[:-1]), replace(good, grid_id=bad.id)):
            with patch.object(c, "_relief_finishing_l_snapshot", return_value=wrong):
                self.click(dialog)
            self.assertIsNone(plot.snapshot)
            self.assertIn("PREVIEW_MISMATCH", self.label(dialog, "error"))
        self.entry(dialog, "CutoutTop").setText("1e-900")
        self.click(dialog)
        self.assertIn("有限、可表示", self.label(dialog, "error"))
        self.assertIsNone(plot.snapshot)
        self.fill_corner(dialog, [4, 1, 5, 2])
        self.click(dialog)
        self.assertIn("INVALID_RELIEF_L_BOUNDARY", self.label(dialog, "error"))
        self.fill_corner(dialog, corner)
        self.populate(dialog, bad, spec)
        self.click(dialog)
        self.assertIsNone(plot.snapshot)
        self.assertIn("RELIEF_FINISHING_Z_RANGE", self.label(dialog, "error"))
        self.assertEqual(self.label(dialog, "reliefFinishingDetail"), "")
        self.populate(dialog, source, spec)
        mode = self.mode(dialog)
        mode.setCurrentIndex(mode.findData("rectangle"))
        self.assertEqual(self.entry(dialog, "CutoutLeft").text(), "")
        with patch.object(c, "_relief_finishing_l_snapshot") as unused:
            self.click(dialog)
            unused.assert_not_called()
        self.assertEqual(plot.snapshot.scope, "offline_relief_parallel_finishing_preview")
        self.assertEqual(plot._cutout, ())
        self.select_l(dialog)
        self.click(dialog)
        self.assertIn("缺角左界", self.label(dialog, "error"))
        self.assertIsNone(plot.snapshot)
        self.assertEqual(self.state(), before)

    def test_late_field_mode_hide_and_revision_callbacks_cannot_repaint_old_l(self):
        source = core.heights()
        self.install(source)
        c = self.window.commands
        spec, corner = core.setup(), core.box_for(False, False)
        before = self.state()
        dialog = self.open()
        self.populate(dialog, source, spec)
        self.select_l(dialog)
        self.fill_corner(dialog, corner)
        actual = c._relief_finishing_l_snapshot

        def field_aba():
            field = self.entry(dialog, "CutoutLeft")
            old = field.text()
            field.setText("7")
            field.setText(old)

        def mode_aba():
            self.mode(dialog).setCurrentIndex(0)
            self.select_l(dialog)
            self.fill_corner(dialog, corner)

        def hide_then_show():
            dialog.hide()
            self.app.processEvents()
            dialog.show()
            self.app.processEvents()

        for change in (field_aba, mode_aba, hide_then_show):
            def late(*args, **kwargs):
                snapshot = actual(*args, **kwargs)
                change()
                return snapshot

            with patch.object(c, "_relief_finishing_l_snapshot", side_effect=late):
                self.click(dialog)
            self.assertIsNone(self.plot(dialog).snapshot)
            self.assertEqual(self.label(dialog, "reliefFinishingSummary"), "")
            self.assertEqual(self.label(dialog, "reliefFinishingDetail"), "")
            self.assertTrue(self.preview(dialog).isEnabled())
        self.click(dialog)
        self.assertIsNotNone(self.plot(dialog).snapshot)
        self.assertEqual(self.state(), before)
        c.create_line([17, 19], [18, 23], **c.guard())
        self.assertIsNone(self.plot(dialog).snapshot)
        self.assertIn("版本", self.label(dialog, "error"))
        self.click(dialog)
        self.assertIsNone(self.plot(dialog).snapshot)
        self.assertEqual(self.state()[-1], before[-1])
