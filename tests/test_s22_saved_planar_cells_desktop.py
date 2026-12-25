"""Actual Qt saved planar playback and read-only whole-cell MCP parity."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget
from shiboken6 import isValid

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import PlaybackReview
from test_s22_planar_playback import SAMPLE
import test_s22_planar_playback_desktop as old_ui
import test_s22_saved_planar_cells as shared

_TOOL = "inspect_planar_playback_cells"
_RAW = "10.5, 9, 11, 9.5\n1，1，2，2"
_CELLS = [[10.5, 9., 11., 9.5], [1., 1., 2., 2.]]


class S22SavedPlanarCellsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = old_ui.S22PlanarDesktopTests.setUp
    state = old_ui.S22PlanarDesktopTests.state
    action = old_ui.S22PlanarDesktopTests.action
    open = old_ui.S22PlanarDesktopTests.open
    control = staticmethod(old_ui.S22PlanarDesktopTests.control)
    choose = old_ui.S22PlanarDesktopTests.choose
    assert_clear = old_ui.S22PlanarDesktopTests.assert_clear
    assert_action = old_ui.S22PlanarDesktopTests.assert_action
    save = old_ui.S22PlanarDesktopTests.save
    scene = shared.S22SavedPlanarCellsTests.scene

    def controls(self, dialog):
        self.pick = self.control(dialog, QComboBox, "Operation")
        self.go = self.control(dialog, QPushButton, "Prepare")
        self.review = self.control(dialog, PlaybackReview, "Review")
        self.tabs = self.control(dialog, QTabWidget, "Tabs")
        self.assertEqual([self.tabs.tabText(i) for i in range(self.tabs.count())], ["分层样点", "整格复核", "目标深度联合整格"])
        for key, kind in (("Toggle", QPushButton), ("Bind", QPushButton), ("Inspect", QPushButton),
                          ("Input", QPlainTextEdit), ("Table", QTableWidget), ("Binding", QLabel),
                          ("Status", QLabel), ("Source", QLabel), ("Scope", QLabel)):
            control = self.control(dialog, kind, "Cell" + key)
            self.assertIsNotNone(control, key)
            setattr(self, "w_" + key, control)

    def pick_id(self, value):
        self.pick.setCurrentIndex(next(i for i in range(1, self.pick.count())
                                       if self.pick.itemData(i)["operation_id"] == value))

    def rows(self):
        return [self.w_Table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(self.w_Table.rowCount())]

    def registered(self, command, request):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.root).call_tool(command, request)
                call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def test_real_action_two_explicit_controls_without_spacing_same_registered_mcp(self):
        _, oid, _, _ = self.scene((654_001.125, -562_024.25))
        c = self.c
        before, transform = self.state(), self.window.canvas.transform()
        dialog = self.open()
        self.controls(dialog)
        def cells(x0, y0, x1, y1):
            return [654_001.+x0, -562_024.5+y0, 654_001.+x1, -562_024.5+y1]
        boxes = [cells(*b) for b in _CELLS]
        raw = "\n".join("，".join(map(str, box)) for box in boxes)

        with (patch.object(c, "_planar_playback_snapshot", wraps=c._planar_playback_snapshot) as playback,
              patch.object(c, "inspect_toolpath_model", wraps=c.inspect_toolpath_model) as source,
              patch.object(c, _TOOL, wraps=getattr(c, _TOOL)) as proof):
            self.assertEqual((self.pick.currentIndex(), self.tabs.currentIndex()), (0, 0))
            QTest.mouseClick(self.w_Toggle, Qt.MouseButton.LeftButton)
            self.assertEqual(self.tabs.currentIndex(), 1)
            self.assertFalse(self.w_Bind.isEnabled())
            self.assertFalse(self.w_Input.isEnabled())
            self.w_Bind.clicked.emit()
            self.w_Inspect.clicked.emit()
            self.pick_id(oid)
            source.assert_not_called()
            proof.assert_not_called()
            playback.assert_not_called()
            self.assertEqual(self.control(dialog, QLineEdit, "SpacingX").text(), "")
            self.assertEqual(self.control(dialog, QLineEdit, "SpacingY").text(), "")
            self.assertEqual(self.w_Input.toPlainText(), "")
            self.assertTrue(self.w_Bind.isEnabled())
            self.assertFalse(self.w_Inspect.isEnabled())
            QTest.mouseClick(self.w_Bind, Qt.MouseButton.LeftButton)
            source.assert_called_once_with([oid], **c.guard())
            self.assertTrue(self.w_Input.isEnabled())
            self.assertEqual(self.w_Input.toPlainText(), "")
            proof.assert_not_called()
            self.w_Input.setPlainText(raw)
            self.assertEqual(self.rows(), [])
            proof.assert_not_called()
            QTest.mouseClick(self.w_Inspect, Qt.MouseButton.LeftButton)
            proof.assert_called_once()
            payload = proof.call_args.kwargs
            self.assertEqual(payload["operation_id"], oid)
            self.assertEqual(payload["cells_work_xy_mm"], boxes)
            self.assertIn(payload["model_hash"], self.w_Source.text())
            self.assertIn("图纸 (0.125, 0.25)", self.w_Source.text())
            self.assertIn("未知不等于未切", self.w_Scope.text())
            self.assertEqual([c["status"] for c in self.rows()], ["proven_nominal", "unknown"])
            self.assertEqual([self.w_Table.item(1, i).text() for i in (2, 3, 4, 5)],
                             ["未知（不等于未切）", "—", "—", "—"])
            witness = self.rows()[0]["witness"]
            self.assertEqual([self.w_Table.item(0, i).text() for i in (3, 4, 5)],
                             ["-2.625", "2", str(witness["action_index"])])
            self.assert_clear(self.review)
            self.assertEqual(self.window.canvas.transform(), transform)
            playback.assert_not_called()
            source.assert_called_once()
        model = self.registered("inspect_toolpath_model", {"operation_ids": [oid], **c.guard()})["result"]
        self.assertEqual(payload["model_hash"], model["model_hash"])
        original_rows = self.rows()
        self.assertEqual(original_rows, self.registered(_TOOL, payload)["result"]["cells"])
        self.tabs.setCurrentIndex(0)
        self.choose(dialog, oid, SAMPLE)
        self.go.click()
        frozen_points = self.review.snapshot
        self.assertEqual(frozen_points.source.model_hash, payload["model_hash"])
        self.review.frames.setCurrentIndex(2)
        self.w_Toggle.click()
        self.w_Bind.click()
        self.assertIn(frozen_points.source.model_hash, self.w_Source.text())
        self.w_Input.setPlainText(raw)
        self.w_Inspect.click()
        self.assertEqual(self.rows(), original_rows)
        self.tabs.setCurrentIndex(0)
        self.assertIs(self.review.snapshot, frozen_points)
        self.assertEqual(self.review.frame_index, 2)
        self.assertEqual(self.state(), before)

    def test_real_true_arc_playback_preserved_and_cell_binding_reports_unsupported(self):
        c = self.c
        _, oid = self.save((4.125, -8.625), "curved")
        before = self.state()
        dialog = self.open()
        self.controls(dialog)
        self.choose(dialog, oid, SAMPLE)
        QTest.mouseClick(self.go, Qt.MouseButton.LeftButton)
        snapshot = self.review.snapshot
        self.assertIsNotNone(snapshot)
        self.review.frames.setCurrentIndex(len(snapshot.frames)-1)
        frame = snapshot.frames[self.review.frame_index]
        index = next(i for i, p in enumerate(frame.points) if p.last_lowering_action_index is not None
                     and snapshot.source.steps[p.last_lowering_action_index].arc is not None)
        self.review.plot.probed.emit(index)
        self.review.last.click()
        self.assert_action(self.review, frame.points[index].last_lowering_action_index)
        detail = self.review.action_detail.text()
        self.review.frames.setCurrentIndex(0)
        self.review.play.click()
        self.assertTrue(self.review.timer.isActive())
        self.w_Toggle.click()
        self.assertIs(self.review.snapshot, snapshot)
        self.assertFalse(self.review.timer.isActive())
        self.assertEqual(self.review.frame_index, 0)
        with patch.object(c, _TOOL, wraps=getattr(c, _TOOL)) as proof:
            self.w_Bind.click()
            self.assertIn("UNSUPPORTED_PLANAR_CELL_MOTION", self.w_Binding.text())
            self.assertIn("不用弦替代", self.w_Binding.text())
            self.w_Inspect.clicked.emit()
            proof.assert_not_called()
            self.assertFalse(self.w_Input.isEnabled())
            self.assertEqual(self.rows(), [])
        issue = self.registered(_TOOL, {"operation_id": oid, "model_hash": snapshot.source.model_hash,
                                       "cells_work_xy_mm": _CELLS, **c.guard()})
        self.assertEqual(issue["error"]["code"], "UNSUPPORTED_PLANAR_CELL_MOTION")
        self.tabs.setCurrentIndex(0)
        self.assertIs(self.review.snapshot, snapshot)
        self.assertFalse(self.review.timer.isActive())
        self.review.frames.setCurrentIndex(len(snapshot.frames)-1)
        self.review.plot.probed.emit(index)
        self.review.last.click()
        self.assertEqual(self.review.action_detail.text(), detail)
        self.assertEqual(self.state(), before)

    def test_binding_and_proof_aba_hide_mismatched_source_and_disabled_do_not_repopulate(self):
        c = self.c
        ids, oid, params, _ = self.scene()
        other = shared.configured(c, [ids[0]], params, "other-line")
        disabled = shared.configured(c, [ids[1]], params, "disabled")
        stale = shared.configured(c, [ids[2]], params, "stale")
        c.cam_set_enabled(disabled, False, **c.guard())
        # Move the stale source only, leaving the separate other-line available.
        c.move_entities([ids[2]], (.125, 0.), **c.guard())
        straight = shared.configured(c, ids[:2], params, "current-line")
        before = self.state()
        dialog = self.open()
        self.controls(dialog)
        self.w_Toggle.click()
        source, proof = c.inspect_toolpath_model, getattr(c, _TOOL)

        def stale_binding(*args, **kwargs):
            result = source(*args, **kwargs)
            self.pick_id(other)
            self.pick_id(straight)
            return result

        for blocked, note in ((disabled, "停用"), (stale, "过期"), (oid, "过期")):
            self.pick_id(blocked)
            with patch.object(c, "inspect_toolpath_model", wraps=source) as checked:
                self.w_Bind.clicked.emit()
                checked.assert_not_called()
            self.assertIn(note, self.w_Binding.text())
            self.assertFalse(self.w_Bind.isEnabled())
            self.assertEqual(self.rows(), [])
        self.pick_id(straight)
        with patch.object(c, "inspect_toolpath_model", side_effect=stale_binding) as checked:
            self.w_Bind.click()
            checked.assert_called_once()
            self.assertEqual(self.w_Source.text(), "")
        self.w_Bind.click()
        self.assertTrue(self.w_Input.isEnabled())
        self.w_Input.setPlainText(_RAW)

        def edited(**kwargs):
            result = proof(**kwargs)
            self.w_Input.setPlainText("1,2,3,4")
            self.w_Input.setPlainText(_RAW)
            return result

        def switched(**kwargs):
            result = proof(**kwargs)
            self.tabs.setCurrentIndex(0)
            self.tabs.setCurrentIndex(1)
            return result

        def other_source(**kwargs):
            return proof(**kwargs) | {"operation_id": other}

        def hidden(**kwargs):
            result = proof(**kwargs)
            dialog.hide()
            dialog.show()
            self.app.processEvents()
            return result

        for callback in (edited, switched, other_source, hidden):
            with self.subTest(callback=callback.__name__):
                self.w_Toggle.click()
                self.w_Bind.click()
                self.w_Input.setPlainText(_RAW)
                with patch.object(c, _TOOL, side_effect=callback) as checked:
                    self.w_Inspect.click()
                    checked.assert_called_once()
                self.assertEqual(self.rows(), [])
        self.w_Toggle.click()
        self.w_Bind.click()
        self.w_Input.setPlainText(_RAW)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        self.assertEqual(self.state(), before)
        c.cam_set_enabled(straight, False, **c.guard())
        self.assertFalse(isValid(self.w_Table) and self.w_Table.rowCount())
        self.assertFalse(isValid(self.w_Inspect) and self.w_Inspect.isEnabled())

    def test_reopen_reads_fresh_model_and_other_dialog_has_no_cell_tab(self):
        c = self.c
        _, oid, _, _ = self.scene()
        dialog = self.open()
        self.controls(dialog)
        self.pick_id(oid)
        self.w_Toggle.click()
        self.w_Bind.click()
        self.w_Input.setPlainText(_RAW)
        first = self.w_Source.text()
        with patch.object(c, _TOOL, wraps=getattr(c, _TOOL)) as check:
            self.w_Inspect.click()
            prior = check.call_args.kwargs
        rows = self.rows()
        self.assertTrue(rows)
        path = Path(c.save_project_as(self.root / "fresh.cad.json", **c.guard())["path"])
        baseline = path.read_bytes()
        c.open_project(path, **c.guard())
        self.app.processEvents()
        self.assertFalse(isValid(self.w_Table) and self.w_Table.rowCount())
        dialog = self.open()
        self.controls(dialog)
        self.assertEqual(self.pick.currentIndex(), 0)
        self.pick_id(oid)
        self.w_Toggle.click()
        self.assertEqual(self.w_Source.text(), "")
        self.w_Bind.click()
        self.assertNotEqual(self.w_Source.text(), first)
        self.assertNotIn(prior["model_hash"], self.w_Source.text())
        self.w_Input.setPlainText(_RAW)
        self.w_Inspect.click()
        self.assertEqual(self.rows(), rows)
        self.assertEqual(path.read_bytes(), baseline)
        self.assertEqual(self.registered(_TOOL, prior)["error"]["code"], "STALE_DOCUMENT")
        old_ui.save_relief(c, old_ui.grid_at())
        relief = self.open(planar=False)
        self.assertIsNone(relief.findChild(QTabWidget))
        self.assertIsNone(self.control(relief, QPushButton, "CellToggle"))
        self.assertEqual(path.read_bytes(), baseline)
