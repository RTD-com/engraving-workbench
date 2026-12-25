"""Actual Qt menu and shared MCP evidence for the dual-L region whole-cell page."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget
from shiboken6 import isValid

from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as review
import test_s18_orthogonal_l_perimeter_desktop as single_l
import test_s18_orthogonal_l_perimeter_two_desktop as dual_l
import test_s18_two_rectangular_islands_desktop as dual

_PREFIX = "rectangularIslandCell"
_TOOL = "inspect_engraving_region_preview_cells"
_POINT = "inspect_engraving_region_preview_points"
_RAW = "69.875，51.875，70.125，52.125\n14.875, 50.875, 15.125, 51.125"
_EXPECTED = [[69.875, 51.875, 70.125, 52.125], [14.875, 50.875, 15.125, 51.125]]


class S22EngravingRegionPreviewCellsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.setUp
    open = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.open
    action = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.action
    polygon = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.polygon
    make_circle = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.make_circle
    fields = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.fields
    check = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.check
    ready = review.EngravingRegionReviewDesktopTests.ready
    add_island = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.add_island
    widget = staticmethod(dual_l.S18OrthogonalLPerimeterTwoDesktopTests.widget)
    state = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.state
    field = staticmethod(dual_l.S18OrthogonalLPerimeterTwoDesktopTests.field)
    click = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.click
    status = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.status
    fill = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.fill
    overlay = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.overlay
    scene = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.scene
    selectors = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.selectors
    from_review = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.from_review
    enter = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.enter
    prepare = dual_l.S18OrthogonalLPerimeterTwoDesktopTests.prepare

    def controls(self, dialog):
        self.tabs = dialog.findChild(QTabWidget, "rectangularIslandProbeTabs")
        self.assertEqual([self.tabs.tabText(i) for i in range(self.tabs.count())],
                         ["配方与分层刀路", "样点复核", "整格复核"])
        for key, kind in (("Toggle", QPushButton), ("Inspect", QPushButton), ("Input", QPlainTextEdit),
                          ("Table", QTableWidget), ("Status", QLabel), ("Source", QLabel), ("Scope", QLabel)):
            control = dialog.findChild(kind, _PREFIX + key)
            self.assertIsNotNone(control, key)
            setattr(self, "w_" + key, control)

    def active_cells(self):
        anchor = dual_l._FAR
        rim, ids, unrelated, _ = self.scene(anchor, mirrored=True)
        dialog = self.enter(rim, ids)
        self.controls(dialog)
        self.prepare(dialog, anchor)
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.assertEqual(self.tabs.currentIndex(), 2)
        return dialog, (rim, ids, unrelated)

    def rows(self):
        return [self.w_Table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(self.w_Table.rowCount())]

    def registered(self, request):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.folder).call_tool(_TOOL, request)
                call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def test_actual_qaction_same_mcp_cells_without_automatic_preview_or_overlay(self):
        anchor = dual_l._FAR
        rim, ids, unrelated, _ = self.scene(anchor, mirrored=True)
        self.c.select_entities([unrelated])
        before, transform = self.state(), self.window.canvas.transform()
        dialog = self.enter(rim, ids)
        self.controls(dialog)
        c = self.c
        calc = getattr(c, _TOOL)
        with (patch.object(c, _TOOL, wraps=calc) as check,
              patch.object(c, _POINT, wraps=getattr(c, _POINT)) as points,
              patch.object(c, "preview_engraving_region_toolpath", wraps=c.preview_engraving_region_toolpath) as separate,
              patch.object(c, "_engraving_region_toolpath_snapshot", wraps=c._engraving_region_toolpath_snapshot) as path):
            self.assertFalse(self.tabs.isTabEnabled(2))
            self.assertFalse(self.w_Toggle.isEnabled())
            self.w_Toggle.clicked.emit()
            self.w_Inspect.clicked.emit()
            check.assert_not_called()
            path.assert_not_called()
            self.prepare(dialog, anchor)
            self.assertFalse(self.tabs.isTabEnabled(2))
            self.click(dialog, "Preview")
            path.assert_called_once()
            overlay = self.overlay()
            self.assertTrue(overlay)
            self.assertTrue(self.tabs.isTabEnabled(2))
            self.assertTrue(self.tabs.isTabEnabled(1))
            self.assertIn("不代表整件覆盖、实际去料或可上机", self.w_Scope.text())
            self.assertEqual(self.tabs.currentIndex(), 0)
            QTest.mouseClick(self.w_Toggle, Qt.MouseButton.LeftButton)
            self.assertEqual(self.tabs.currentIndex(), 2)
            self.assertEqual(self.w_Input.toPlainText(), "")
            self.assertFalse(self.w_Inspect.isEnabled())
            self.w_Input.setPlainText(_RAW)
            check.assert_not_called()
            points.assert_not_called()
            self.assertEqual(self.rows(), [])
            QTest.mouseClick(self.w_Inspect, Qt.MouseButton.LeftButton)
            check.assert_called_once()
            self.assertEqual(path.call_count, 2)  # One visible preview, then the shared read-only proof revalidates it.
            separate.assert_not_called()
            payload = check.call_args.kwargs
            self.assertEqual(payload["island_ids"], ids)
            self.assertEqual(payload["cells_work_xy_mm"], _EXPECTED)
            self.assertIn(payload["model_hash"], self.w_Source.text())
            self.assertIn(str(anchor[0]), self.w_Source.text())
            rows = self.rows()
            self.assertEqual([row["status"] for row in rows], ["unknown", "proven_nominal"])
            self.assertEqual([self.w_Table.item(0, n).text() for n in (2, 3, 4, 5)], ["未知（不等于未切）", "—", "—", "—"])
            self.assertEqual([self.w_Table.item(1, n).text() for n in (2, 3, 4, 5)],
                             ["单切线整格已证", "-1.625", "2", str(rows[1]["witness"]["action_index"])])
            self.assertIn("动作编号均从 0 起", self.w_Status.text())
            self.assertEqual(self.overlay(), overlay)
            self.assertEqual(self.window.canvas.transform(), transform)

            point_input = dialog.findChild(QPlainTextEdit, "rectangularIslandProbeInput")
            point_button = dialog.findChild(QPushButton, "rectangularIslandProbeInspect")
            self.tabs.setCurrentIndex(1)
            self.assertEqual(self.rows(), [])
            self.assertEqual(self.w_Input.toPlainText(), _RAW)
            point_input.setPlainText("15, 51")
            point_button.click()
            points.assert_called_once()
            self.assertEqual(points.call_args.kwargs["model_hash"], payload["model_hash"])
            self.tabs.setCurrentIndex(2)
            self.assertEqual(self.rows(), [])
            check.assert_called_once()
            self.assertEqual(self.overlay(), overlay)
        wire = self.registered(payload)
        self.assertTrue(wire["ok"])
        self.assertEqual(rows, wire["result"]["cells"])
        self.assertEqual(self.state(), before)

    def test_failed_mismatched_or_late_results_cannot_repopulate_pages(self):
        dialog, _ = self.active_cells()
        frozen = self.state()
        core = getattr(self.c, _TOOL)
        overlay = self.overlay()
        self.w_Input.setPlainText(_RAW)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        for raw in ("12,13", "1e-1000, 2, 3, 4", "0, 2, inf, 5", "1, 2, 3, 4\n"*33):
            with self.subTest(raw=raw), patch.object(self.c, _TOOL, wraps=core) as checked:
                self.w_Input.setPlainText(raw)
                self.assertEqual(self.rows(), [])
                self.w_Inspect.click()
                checked.assert_not_called()
                self.assertIn("未复核整格", self.w_Status.text())
        for raw in ("5,5,4,6", "-10, 4, 3, 5", "1,2,3,4\n1,2,3,4"):
            with self.subTest(raw=raw), patch.object(self.c, _TOOL, wraps=core) as checked:
                self.w_Input.setPlainText(raw)
                self.w_Inspect.click()
                checked.assert_called_once()
                self.assertEqual(self.rows(), [])
                self.assertIn("未复核整格", self.w_Status.text())
        self.w_Input.setPlainText(_RAW)

        def edited(**kwargs):
            self.w_Inspect.clicked.emit()  # Reentry while the original call is in flight.
            result = core(**kwargs)
            self.w_Input.setPlainText("1,2,3,4")
            self.w_Input.setPlainText(_RAW)
            return result

        def switched(**kwargs):
            result = core(**kwargs)
            self.tabs.setCurrentIndex(1)
            self.tabs.setCurrentIndex(2)
            return result

        def different(**kwargs):
            return core(**kwargs) | {"source_model_hash": "a"*64}

        def malformed(**kwargs):
            result = core(**kwargs)
            rows = [*result["cells"]]
            rows[-1] = rows[-1] | {"witness": None}
            return result | {"cells": rows}

        def failed(**kwargs):
            raise WorkbenchError("INVALID_PLANAR_PLAYBACK_PATH", "末动作不连贯。")

        for effect in (edited, switched, different, malformed, failed):
            with self.subTest(effect=effect.__name__), patch.object(self.c, _TOOL, side_effect=effect) as checked:
                self.w_Inspect.click()
                checked.assert_called_once()
                self.assertTrue(self.w_Inspect.isEnabled())
                self.assertEqual(self.rows(), [])
                self.assertEqual(self.overlay(), overlay)
        self.assertIn("末动作不连贯", self.w_Status.text())
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        self.tabs.setCurrentIndex(0)
        step = self.field(dialog, QLineEdit, "Depth")
        original = step.text()
        step.setText("2.5")
        step.setText(original)
        self.assertFalse(self.tabs.isTabEnabled(2))
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), frozen)

    def test_hide_selection_aba_layer_revision_and_other_modes_never_reuse_proof(self):
        dialog, (rim, ids, unrelated) = self.active_cells()
        core = getattr(self.c, _TOOL)

        def hidden(**kwargs):
            result = core(**kwargs)
            dialog.hide()
            dialog.show()
            self.app.processEvents()
            return result

        self.w_Input.setPlainText(_RAW)
        with patch.object(self.c, _TOOL, side_effect=hidden) as checked:
            self.w_Inspect.click()
            checked.assert_called_once()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.tabs.isTabEnabled(2))
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.overlay(), ())

        self.prepare(dialog, dual_l._FAR)
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText(_RAW)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        selection, epoch = list(self.c.document.selection), self.c.document.selection_epoch
        self.c.select_entities([rim] if selection != [rim] else [unrelated])
        self.c.select_entities(selection)
        self.assertGreater(self.c.document.selection_epoch, epoch)
        self.assertFalse(isValid(self.w_Table) and self.w_Table.rowCount())
        self.assertEqual(self.overlay(), ())

        dialog = self.enter(rim, ids)
        self.controls(dialog)
        self.prepare(dialog, dual_l._FAR)
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText(_RAW)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        stationary = self.state()[-1]
        self.c.update_layer("0", locked=True, **self.c.guard())
        self.assertFalse(isValid(self.w_Table) and self.w_Table.rowCount())
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], stationary)
        self.c.update_layer("0", locked=False, **self.c.guard())

        single_rim, island, _ = single_l.S18OrthogonalLPerimeterDesktopTests.scene(self, single_l._NEAR)
        single = single_l.S18OrthogonalLPerimeterDesktopTests.enter(self, single_rim, island)
        self.assertIsNone(single.findChild(QPushButton, _PREFIX + "Toggle"))
        self.assertEqual(single.findChild(QTabWidget, "rectangularIslandProbeTabs").count(), 2)
        old_rim, left, right, _ = dual.S18TwoRectangularIslandsDesktopTests.scene(self)
        panel, _, button = self.selectors(old_rim, [left, right])
        ordinary = dual.S18TwoRectangularIslandsDesktopTests.enter(self, panel, button)
        self.assertIsNone(ordinary.findChild(QPushButton, _PREFIX + "Toggle"))
        self.assertEqual(ordinary.findChild(QTabWidget, "rectangularIslandProbeTabs").count(), 2)
        self.assertEqual(self.state()[-1], stationary)

    def test_pending_proof_does_not_recover_from_minimize_close_or_command_switch(self):
        for reason in ("minimize", "close", "switch"):
            with self.subTest(reason=reason):
                dialog, _ = self.active_cells()
                self.w_Input.setPlainText(_RAW)
                before = self.state()
                core = getattr(self.c, _TOOL)

                def retire(**kwargs):
                    result = core(**kwargs)
                    if reason == "minimize":
                        dialog.showMinimized()
                        self.app.processEvents()
                        dialog.showNormal()
                    elif reason == "close":
                        QTest.mouseClick(self.field(dialog, QPushButton, "Close"), Qt.MouseButton.LeftButton)
                    else:
                        self.open()
                    self.app.processEvents()
                    return result

                with patch.object(self.c, _TOOL, side_effect=retire) as checked:
                    self.w_Inspect.click()
                    checked.assert_called_once()
                self.assertFalse(isValid(self.w_Table) and self.w_Table.rowCount())
                self.assertEqual(self.overlay(), ())
                if isValid(self.w_Toggle):
                    self.assertFalse(self.w_Toggle.isEnabled())
                self.assertEqual(self.state(), before)
