"""Real menu confirmation, native reopen and separate refresh of a v20 recipe."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMenu, QPushButton

from engraving import relief_job
from engraving.document import RoughBallReliefOperation, WorkbenchError
from engraving.relief_process_panel import PAGE_SIZE
from engraving.relief_rough_ball_panel import SAVED_DIALOG_TITLE, _Review
import test_s19_relief_ball_finishing as ball
import test_s20_relief_rough_ball as core
import test_s20_relief_rough_ball_desktop as gui
import test_s20_two_tool_relief as old_flat
import test_s21_saved_rough_ball_relief as saved
import test_s21_saved_two_tool_relief as old
import test_s21_saved_two_tool_relief_desktop as old_gui


class SavedRoughBallDesktopTests(unittest.TestCase):
    ui = gui.RoughBallDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.ui.setUpClass()
        cls.application = cls.ui.application

    setUp, close_window, action = ui.setUp, ui.close_window, ui.action
    install, state, tool = ui.install, ui.state, ui.tool
    control, review = staticmethod(ui.control), staticmethod(ui.review)
    label, input, phase, tabs = ui.label, ui.input, ui.phase, ui.tabs
    open, prepare, fill, select_phase = ui.open, ui.prepare, ui.fill, ui.select_phase
    assert_real_rows, assert_cleared, empty = ui.assert_real_rows, ui.assert_cleared, ui.empty

    def button(self, dialog, suffix):
        return self.control(dialog, QPushButton, suffix)

    @staticmethod
    def error(dialog):
        return dialog.findChild(QLabel, "error").text()

    def open_saved(self, operation_id):
        def choose(_owner, _title, _label, choices, **_):
            exact = next(line for line in choices if line.split(". ")[1].startswith(operation_id[:8]))
            self.assertIn("平底粗与球刀精离线复核", exact)
            return exact, True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=choose),
              patch.object(self.window, "_make_cam_panel", side_effect=AssertionError("no planar path window"))):
            action = self.action("查看保存的工序…")
            self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
            action.trigger()
        dialog = self.window._operation_form
        self.assertEqual((dialog.windowTitle(), dialog.objectName()), (SAVED_DIALOG_TITLE, "reliefRoughBallSavedDialog"))
        self.assertEqual(self.label(dialog, "OperationId"), operation_id)
        self.assertIsNone(self.phase(dialog).currentData())
        self.assert_cleared(self.review(dialog))
        return dialog

    def trial(self, grid, spec):
        dialog = self.open()
        self.fill(dialog, grid, spec)
        save = self.button(dialog, "Save")
        self.assertFalse(save.isEnabled())
        QTest.mouseClick(self.prepare(dialog), Qt.MouseButton.LeftButton)
        self.assertEqual(self.error(dialog), "")
        self.assertTrue(save.isEnabled())
        return dialog

    def compare_page(self, dialog, operation_id, *, candidate=False):
        review = self.review(dialog)
        phase = self.phase(dialog).currentData()
        page = review.snapshot.page(review.offset, PAGE_SIZE)
        args = self.c.guard() | dict(operation_id=operation_id, phase=phase, offset=review.offset, limit=PAGE_SIZE)
        if candidate:
            expected = self.tool(saved._REFRESH, args | {"refresh_hash": page["plan_hash"]})
            self.assertTrue(expected["would_change"])
            expected = expected["preview"]
        else:
            expected = self.tool(saved._READ, args | {"plan_hash": page["plan_hash"]})
        self.assertEqual({key: value for key, value in page.items() if key != "stages"}, expected)
        self.assert_real_rows(dialog, expected)
        self.assertTrue(expected["review_only"])
        self.assertFalse(any(expected[key] for key in ("stock_transition_verified", "machine_ready", "can_write_eng",
                                                       "tool_change_planned", "writes_files", "supports_export")))
        return expected

    def test_menu_confirm_once_normal_save_reopen_near_far_and_v17_isolated(self):
        for i, (anchor, mirror) in enumerate((((0., 0.), False), (ball._FAR, True))):
            with self.subTest(mirrored=mirror):
                grid, setup = ball.fixture(anchor, mirrored=mirror, crest=True)
                grid = replace(grid, id=f"saved-source-{i}")
                self.install(grid)
                label = self.c.create_line([3, 6], [5, 8], **self.c.guard())["entity_id"]
                self.c.select_entities([label])
                spec = core.spec_pair(setup)
                if i == 0:
                    old_args = self.c.guard() | dict(grid_id=grid.id, spec=old_flat.two_tools(
                        setup | {"tool": setup["tool"] | {"kind": "flat_end"}}))
                    viewed = self.tool(old_flat._TOOL, old_args | dict(phase="finish", limit=1))
                    old_id = self.tool(old._CONFIRM, old_args | dict(request_id="different-v17",
                                                                   plan_hash=viewed["plan_hash"]))["operation_id"]
                baseline = self.state()
                dialog = self.trial(grid, spec)
                self.assertEqual(self.state(), baseline)
                store = self.button(dialog, "Save")
                self.select_phase(dialog, "finish")
                initial = self.review(dialog).snapshot.group
                real = self.c._solve_bound_rough_ball_relief

                def duplicate_during_commit(*args, **kwargs):
                    store.clicked.emit()
                    return real(*args, **kwargs)

                with patch.object(self.c, "_solve_bound_rough_ball_relief", side_effect=duplicate_during_commit) as solve:
                    QTest.mouseClick(store, Qt.MouseButton.LeftButton)
                    store.clicked.emit()
                    solve.assert_called_once()
                self.assertIsNone(self.window._operation_form)
                self.assertIn("另行保存工程", self.window.status.text())
                record = self.c.document.drawing.cam_operations[-1]
                self.assertIs(type(record), RoughBallReliefOperation)
                self.assertEqual(record.plan_hash, initial.plan_hash)
                self.assertEqual(self.state()[-1], baseline[-1])
                self.assertEqual(self.c.document.selection, (label,))
                self.c.undo(**self.c.guard())
                self.assertNotIn(record, self.c.document.drawing.cam_operations)
                self.c.redo(**self.c.guard())

                path = self.workspace / f"平粗球精 {i}.cad.json"
                with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                    self.action("另存为").trigger()
                content = path.read_bytes()
                archive = json.loads(content)
                self.assertEqual(archive["schema_version"], 20)
                self.assertEqual(archive["cam_operations"][-1]["parameters"], spec)
                self.assertEqual(set(archive["cam_operations"][-1]), old._FIELDS)
                with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                    self.action("打开工程").trigger()
                self.assertEqual(self.c.document.project_path, path)
                self.assertEqual(self.c.document.drawing.cam_operations[-1], record)
                before_read = self.state()
                with patch.object(self.c, "_solve_bound_rough_ball_relief", wraps=real) as solve:
                    dialog = self.open_saved(record.id)
                    dialog.resize(975, 570)
                    solve.assert_not_called()
                    self.assertEqual(self.label(dialog, "SavedGrid"), grid.id)
                    self.assertFalse(self.button(dialog, "ApplyRefresh").isEnabled())
                    self.assertFalse(self.button(dialog, "Refresh").isEnabled())
                    self.button(dialog, "LoadSaved").click()
                    self.assertIn("当前已存配方", self.label(dialog, "Binding"))
                    self.assertIsNone(self.phase(dialog).currentData())
                    for phase in ("rough", "finish"):
                        self.select_phase(dialog, phase)
                        self.review(dialog).next.click()
                        self.assertEqual(self.review(dialog).offset, PAGE_SIZE)
                        self.assertEqual(self.review(dialog).snapshot.saved.operation_id, record.id)
                    solve.assert_called_once()
                finish = self.compare_page(dialog, record.id)
                self.select_phase(dialog, "rough")
                rough = self.compare_page(dialog, record.id)
                self.assertEqual(rough["plan_hash"], finish["plan_hash"])
                self.assertNotEqual(rough["plan_hash"], rough["preview_plan_hash"])
                self.assertEqual(rough["scope"], relief_job.ROUGH_BALL_SAVED_SCOPE)
                dialog.hide()
                dialog.show()
                self.assert_cleared(self.review(dialog))
                self.assertFalse(self.phase(dialog).isEnabled())
                self.assertEqual(self.state(), before_read)
                self.assertEqual(path.read_bytes(), content)
                if i == 0:
                    legacy = old_gui.SavedTwoToolDesktopTests()
                    legacy.window, legacy.c, legacy.application = self.window, self.c, self.application
                    old_dialog = legacy.open_saved(old_id)
                    legacy.select_phase(old_dialog, "finish")
                    self.assertEqual(legacy.review(old_dialog).table.columnCount(), 7)
                    self.assertNotEqual(old_dialog.windowTitle(), SAVED_DIALOG_TITLE)

    def test_late_ball_or_return_to_retired_preview_cannot_confirm(self):
        grid, setup = ball.fixture(crest=True)
        self.install(grid)
        marker = self.c.create_line([3., 4.], [5., 6.], **self.c.guard())["entity_id"]
        spec = core.spec_pair(setup)
        dialog = self.trial(grid, spec)
        store = self.button(dialog, "Save")
        initial = self.state()
        width = self.input(dialog, "FinishDiameter")
        original_width = width.text()
        width.setText("2.")
        width.setText(original_width)
        store.clicked.emit()
        self.empty(dialog)
        self.assertFalse(store.isEnabled())
        self.assertEqual(self.state(), initial)

        self.prepare(dialog).click()
        self.tabs(dialog).setCurrentIndex(0)
        store.clicked.emit()
        self.empty(dialog)
        self.assertEqual(self.state(), initial)

        self.prepare(dialog).click()
        real = self.c._solve_bound_rough_ball_relief

        def hidden(*args, **kwargs):
            snapshot = real(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return snapshot

        with patch.object(self.c, "_solve_bound_rough_ball_relief", side_effect=hidden):
            store.click()
        self.empty(dialog)
        self.assertEqual(self.state(), initial)
        present = _Review.bind

        def hidden_before_labels(panel, *args, **kwargs):
            dialog.hide()
            dialog.show()
            present(panel, *args, **kwargs)

        with patch.object(_Review, "bind", hidden_before_labels):
            self.prepare(dialog).click()
        self.empty(dialog)
        self.assertEqual(self.state(), initial)
        self.prepare(dialog).click()
        flat = self.c._relief_finishing_snapshot
        with (patch.object(self.c, "_relief_finishing_snapshot", wraps=flat) as rough,
              patch.object(self.c, "_relief_finishing_ball_snapshot",
                           side_effect=WorkbenchError("LATE_FINISH_FAILED", "球头末相无可核截线"))):
            store.click()
            rough.assert_called_once()
        self.assertIn("LATE_FINISH_FAILED", self.error(dialog))
        self.assertFalse(store.isEnabled())
        self.empty(dialog)
        self.assertEqual(self.state(), initial)

        self.prepare(dialog).click()
        self.c.select_entities([marker])
        self.c.select_entities([])
        store.clicked.emit()
        self.empty(dialog)
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        self.assertEqual(self.state()[-1], initial[-1])

    def test_explicit_refresh_late_guard_identity_and_output_remaining_blocked(self):
        grid, setup = ball.fixture()
        self.install(grid)
        self.button(self.trial(grid, core.spec_pair(setup)), "Save").click()
        record, = self.c.document.drawing.cam_operations
        self.install(replace(grid, z_datum_mm=grid.z_datum_mm+.125))
        before = self.state()
        dialog = self.open_saved(record.id)
        self.assertIn("原网格已变化", self.label(dialog, "SavedStatus"))
        load, refresh, apply = (self.button(dialog, name) for name in ("LoadSaved", "Refresh", "ApplyRefresh"))
        self.assertTrue(refresh.isEnabled())
        self.assertFalse(load.isEnabled() or apply.isEnabled())

        real = self.c._refresh_saved_rough_ball_relief
        with patch.object(self.c, "_refresh_saved_rough_ball_relief", wraps=real) as solve:
            refresh.click()
            self.assertTrue(apply.isEnabled())
            self.select_phase(dialog, "finish")
            self.review(dialog).next.click()
            solve.assert_called_once()
        remote = self.compare_page(dialog, record.id, candidate=True)
        self.assertIn("尚未更新原配方", self.label(dialog, "Binding"))
        self.assertEqual(remote["scope"], relief_job.ROUGH_BALL_REFRESH_SCOPE)
        self.assertEqual(self.state(), before)

        real_page = relief_job.SavedRoughBallReliefSnapshot.page
        def wrong_id(snapshot, *args):
            return real_page(snapshot, *args) | {"operation_id": "other-current-operation"}
        with patch.object(relief_job.SavedRoughBallReliefSnapshot, "page", wrong_id):
            self.review(dialog).previous.click()
        self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
        self.assertFalse(apply.isEnabled())
        self.assert_cleared(self.review(dialog))
        self.assertEqual(self.state(), before)

        refresh.click()
        def hidden(*args, **kwargs):
            values = real(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return values
        with patch.object(self.c, "_refresh_saved_rough_ball_relief", side_effect=hidden):
            apply.click()
        self.assertFalse(apply.isEnabled())
        self.assert_cleared(self.review(dialog))
        self.assertEqual(self.state(), before)

        refresh.click()
        with patch.object(self.c, "_relief_finishing_ball_snapshot",
                          side_effect=WorkbenchError("LATE_FINISH_FAILED", "球头末相无可核截线")):
            apply.click()
        self.assertIn("LATE_FINISH_FAILED", self.error(dialog))
        self.assertFalse(apply.isEnabled())
        self.assertEqual(self.state(), before)

        refresh.click()
        dialog.reject()
        apply.clicked.emit()
        self.assertEqual(self.state(), before)
        dialog = self.open_saved(record.id)
        self.button(dialog, "Refresh").click()
        apply = self.button(dialog, "ApplyRefresh")
        QTest.mouseClick(apply, Qt.MouseButton.LeftButton)
        apply.clicked.emit()
        self.assertIsNone(self.window._operation_form)
        self.assertIn("更新原配方", self.window.status.text())
        after, = self.c.document.drawing.cam_operations
        self.assertEqual(replace(after, source_hash=record.source_hash), record)
        self.assertNotEqual(after.source_hash, record.source_hash)
        self.assertEqual(self.state()[-1], before[-1])
        disallowed = self.tool("inspect_eng_write_preflight", self.c.guard() | {"operation_ids": [record.id]}, error=True)
        self.assertEqual(disallowed["code"], "UNSUPPORTED_OPERATION_TYPE")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.cam_operations, (record,))
        self.c.redo(**self.c.guard())
        self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=record.id, enabled=False))
        with patch.object(self.c, "_solve_bound_rough_ball_relief", side_effect=AssertionError("ineligible calculation")):
            for reason in ("已停用", "原高度网格缺失"):
                if reason != "已停用":
                    self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=record.id, enabled=True))
                    self.install()
                dialog = self.open_saved(record.id)
                self.assertIn(reason, self.label(dialog, "SavedStatus"))
                self.assertFalse(any(self.button(dialog, name).isEnabled()
                                     for name in ("LoadSaved", "Refresh", "ApplyRefresh")))
                dialog.reject()
