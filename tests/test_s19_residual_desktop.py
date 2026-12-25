"""Synthetic offscreen S19 residual preview through the real machining menu."""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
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
from engraving.relief_finishing_panel import DIALOG_TITLE, MENU_TITLE, ResidualPlot
from test_s19_relief_finishing import sample_grid, settings


def field_values(spec):
    bounds, tool, frame = spec["bounds_work_mm"], spec["tool"], spec["frame"]
    return dict(zip(("Left", "Bottom", "Right", "Top"), bounds, strict=True),
                ToolId=tool["tool_id"], Diameter=tool["diameter_mm"], FrameId=frame["frame_id"],
                OriginX=frame["origin_drawing_xy_mm"][0], OriginY=frame["origin_drawing_xy_mm"][1],
                StockTop=frame["design_height_at_stock_top_mm"], Thickness=spec["stock_thickness_mm"],
                Stepover=spec["stepover_mm"], MaxSpan=spec["max_span_mm"], SafetyZ=spec["safety_z_mm"])


class S19ResidualDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(self.tear_down_window)
        self.window.show()
        self.app.processEvents()

    def tear_down_window(self):
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def install(self, *grids):
        self.window.commands.document.edit(replace(self.window.commands.document.drawing, height_grids=grids))
        self.window.refresh()

    def action(self, text=MENU_TITLE):
        return next(action for action in self.window.actions() if action.text() == text)

    def open(self):
        self.action().trigger()
        self.app.processEvents()
        return next(dialog for dialog in self.window.findChildren(QDialog)
                    if dialog.windowTitle() == DIALOG_TITLE and dialog.isVisible())

    def populate(self, dialog, grid, spec):
        picker = dialog.findChild(QComboBox, "reliefFinishingGrid")
        picker.setCurrentIndex(picker.findData(grid.id))
        for key, value in field_values(spec).items():
            self.entry(dialog, key).setText(str(value))

    @staticmethod
    def entry(dialog, name):
        return dialog.findChild(QLineEdit, f"reliefFinishing{name}")

    @staticmethod
    def plot(dialog):
        return dialog.findChild(ResidualPlot, "reliefFinishingPlot")

    @staticmethod
    def preview(dialog):
        return dialog.findChild(QPushButton, "reliefFinishingPreview")

    @staticmethod
    def label(dialog, name):
        return dialog.findChild(QLabel, name).text()

    def document_state(self):
        c = self.window.commands
        return deepcopy((c.get_document(), c.document.drawing, c.document.selection))

    def test_shared_immutable_snapshot_once_and_registered_mcp_same_rows(self):
        grid = sample_grid()
        self.install(grid)
        # Select a CAD object, but the command must neither use nor change it.
        c = self.window.commands
        line = c.create_line([20, 23], [25, 23], **c.guard())["entity_id"]
        c.select_entities([line])
        spec = settings() | {"stepover_mm": .29, "max_span_mm": 1.12}  # More than one MCP page.
        before = self.document_state()
        dialog = self.open()
        self.populate(dialog, grid, spec)
        with patch.object(c, "_relief_finishing_snapshot", wraps=c._relief_finishing_snapshot) as wrapped:
            self.preview(dialog).click()
        wrapped.assert_called_once_with(grid.id, spec, **c.guard())
        snap = self.plot(dialog).snapshot
        self.assertIsNotNone(snap)
        self.assertGreater(len(snap.steps), 100)
        self.assertIn(str(snap.residual_max_upper_mm), self.label(dialog, "reliefFinishingSummary"))
        with self.assertRaises(FrozenInstanceError):
            snap.plan_hash = "fake"
        params = snap.parameters
        params["frame"]["origin_drawing_xy_mm"][0] = 99
        self.assertEqual(snap.parameters, spec)

        def request(workspace, tool, args):
            msg = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), msg)

        async def compare():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                args = {"grid_id": grid.id, "spec": spec, **c.guard(), "limit": 100}
                offset = 0
                while offset is not None:
                    result = await api.call_tool("preview_relief_finishing", args)
                    report = result.structured_content["result"]
                    self.assertEqual(snap.page(offset, 100), report)
                    self.assertEqual(report["plan_hash"], snap.plan_hash)
                    offset = report["next_offset"]
                    args |= {"offset": offset, "plan_hash": snap.plan_hash}

        asyncio.run(compare())
        self.assertEqual(before, self.document_state())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_colored_sweeps_have_equal_scale_and_correct_xyz_in_two_frames(self):
        state = []
        for shift in ((0, 0), (628_000., -655_000.)):
            with self.subTest(shift=shift):
                grid = sample_grid(shift=shift, datum=-600)
                self.install(grid)
                dialog = self.open()
                self.populate(dialog, grid, settings(shift=shift))
                self.preview(dialog).click()
                self.app.processEvents()
                plot = self.plot(dialog)
                snap, view = plot.snapshot, plot._view()
                self.assertIsNotNone(snap)
                pix = plot.grab().toImage()
                dpr = pix.devicePixelRatio()

                def color_at(x, y):
                    point = view.to_pixels(x, y)
                    return pix.pixelColor(round(point.x() * dpr), round(point.y() * dpr)).name()

                p, u, v = (view.to_pixels(x, y) for x, y in ((-2, 0), (-1, 0), (-2, 1)))
                self.assertAlmostEqual(u.x() - p.x(), p.y() - v.y())
                residuals = [step.residual_upper_mm for step in snap.steps if step.motion == "cut"]
                self.assertGreater(max(residuals), 1)
                self.assertLess(min(residuals), 1)
                # Non-symmetric summit projects near work (1, 1), not at the declared drawing XY origin.
                self.assertEqual(color_at(1, 1), "#a33547")
                self.assertNotEqual(color_at(5.1, 3.85), color_at(1, 1))
                # Bottom-left corner is inside the rectangle, outside any round cutter footprint and border AA.
                self.assertEqual(color_at(-4.42, -.67), "#e9edf0")
                q = view.to_pixels(1, 1)
                QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=q.toPoint())
                details = self.label(dialog, "reliefFinishingDetail")
                x, y = view.from_pixels(QPointF(q.toPoint()))
                hit = plot._step_at(x, y)
                self.assertIsNotNone(hit)
                index, step = hit
                self.assertIn(f"动作 {index + 1}", details)
                self.assertIn("XYZ (mm)", details)
                self.assertIn(", ".join(map(str, step.start_mm)), details)
                self.assertIn(", ".join(map(str, step.end_mm)), details)
                QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=view.to_pixels(-4.42, -.67).toPoint())
                self.assertIn("未评估区", self.label(dialog, "reliefFinishingDetail"))
                state.append((snap.cut_span_count, snap.residual_max_upper_mm))
                dialog.reject()
        self.assertEqual(state[0][0], state[1][0])
        self.assertAlmostEqual(state[0][1], state[1][1], places=8)

    def test_missing_invalid_or_unknown_inputs_never_leave_a_previous_preview(self):
        self.action().trigger()
        self.assertIn("请先", self.window.status.text())
        grid, unknown = sample_grid(), replace(sample_grid(known=False), id="unverified-native")
        self.install(grid, unknown)
        before = self.document_state()
        dialog = self.open()
        go, plot, picker = self.preview(dialog), self.plot(dialog), dialog.findChild(QComboBox, "reliefFinishingGrid")
        go.click()
        self.assertIsNone(plot.snapshot)
        self.assertIn("明确选择", self.label(dialog, "error"))
        picker.setCurrentIndex(picker.findData(grid.id))
        go.click()
        self.assertIn("左界", self.label(dialog, "error"))
        self.populate(dialog, grid, settings())
        go.click()
        self.assertIsNotNone(plot.snapshot)
        self.entry(dialog, "StockTop").setText("")
        self.assertIsNone(plot.snapshot)
        self.assertEqual(self.label(dialog, "reliefFinishingSummary"), "")
        go.click()
        self.assertIn("料顶设计 Z", self.label(dialog, "error"))
        self.entry(dialog, "StockTop").setText("NaN")
        go.click()
        self.assertIn("INVALID_RELIEF_FINISHING_SETUP", self.label(dialog, "error"))
        self.entry(dialog, "StockTop").setText("12")
        picker.setCurrentIndex(picker.findData(unknown.id))
        go.click()
        self.assertIn("RELIEF_DESIGN_DATUM_REQUIRED", self.label(dialog, "error"))
        self.assertIsNone(plot.snapshot)
        self.assertEqual(before, self.document_state())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_hidden_retired_and_stale_forms_cannot_repaint(self):
        grid = sample_grid()
        self.install(grid)
        dialog = self.open()
        self.populate(dialog, grid, settings())
        go, plot = self.preview(dialog), self.plot(dialog)
        go.click()
        self.assertIsNotNone(plot.snapshot)
        dialog.hide()
        self.assertIsNone(plot.snapshot)
        go.click()
        self.assertIsNone(plot.snapshot)
        dialog.open()
        go.click()
        self.assertIsNotNone(plot.snapshot)
        self.window.showMinimized()
        self.app.processEvents()
        self.assertIsNone(plot.snapshot)
        go.click()
        self.assertIsNone(plot.snapshot)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.assertIsNone(plot.snapshot)
        go.click()
        self.assertIsNotNone(plot.snapshot)
        # An external revision through the same shared Commands callback eagerly invalidates.
        c = self.window.commands
        c.create_line([16, 20], [19, 20], **c.guard())
        self.assertIsNone(plot.snapshot)
        self.assertIn("版本", self.label(dialog, "error"))
        go.click()
        self.assertIsNone(plot.snapshot)
        self.assertEqual(self.label(dialog, "reliefFinishingDetail"), "")
        dialog = self.open()
        self.populate(dialog, grid, settings())
        go, plot = self.preview(dialog), self.plot(dialog)
        go.click()
        self.assertIsNotNone(plot.snapshot)
        self.action("连续多段线").trigger()
        self.assertIsNone(plot.snapshot)
        go.click()
        self.assertIsNone(plot.snapshot)
        dialog = self.open()
        self.populate(dialog, grid, settings())
        go, plot = self.preview(dialog), self.plot(dialog)
        go.click()
        self.assertIsNotNone(plot.snapshot)
        dialog.reject()
        self.assertIsNone(plot.snapshot)
        go.click()
        self.assertIsNone(plot.snapshot)
        self.assertEqual(self.window.canvas._cam_paths, ())
        self.assertEqual(list(self.root.iterdir()), [])
