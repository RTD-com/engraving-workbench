"""The v17 confirmation, ordinary Save As/reopen and two-phase read/update UX."""

from dataclasses import replace
import json
from struct import pack
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMenu, QPushButton

from engraving import relief_job
from engraving.document import TwoToolReliefOperation, WorkbenchError
from engraving.relief_process_panel import PAGE_SIZE
from engraving.relief_two_tool_panel import SAVED_DIALOG_TITLE
import test_s19_relief_rectangular_keepout as geom
import test_s20_two_tool_relief as core
import test_s20_two_tool_relief_desktop as trial
import test_s21_saved_two_tool_relief as saved


class SavedTwoToolDesktopTests(unittest.TestCase):
    fixture = trial.TwoToolDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()
        cls.application = cls.fixture.application

    setUp = fixture.setUp
    close_window = fixture.close_window
    action = fixture.action
    install = fixture.install
    inspect_table = fixture.inspect_table
    tool = fixture.tool
    state = fixture.state
    control = staticmethod(fixture.control)
    label = fixture.label
    input = fixture.input
    fill = fixture.fill
    open = fixture.open
    tabs = fixture.tabs
    phase = fixture.phase
    select_phase = fixture.select_phase
    check_empty = fixture.check_empty
    assert_cleared = fixture.assert_cleared
    review = staticmethod(fixture.review)
    prepare = fixture.prepare

    @staticmethod
    def error(dialog):
        return dialog.findChild(QLabel, "error").text()

    def button(self, dialog, suffix):
        return self.control(dialog, QPushButton, suffix)

    def open_saved(self, operation_id):
        def choose(_owner, _title, _label, choices, **_):
            result = next(c for c in choices if c.split(". ")[1].startswith(operation_id[:8]))
            self.assertIn("浮雕双刀离线复核", result)
            return result, True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=choose),
              patch.object(self.window, "_make_cam_panel", side_effect=AssertionError("wrong planar route"))):
            action = self.action("查看保存的工序…")
            self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
            action.trigger()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), SAVED_DIALOG_TITLE)
        self.assertEqual(self.label(dialog, "OperationId"), operation_id)
        return dialog

    def trial(self, grid, spec):
        dialog = self.open()
        self.fill(dialog, grid, spec)
        QTest.mouseClick(self.prepare(dialog), Qt.MouseButton.LeftButton)
        self.assertEqual(self.error(dialog), "")
        self.assertTrue(self.button(dialog, "Save").isEnabled())
        return dialog

    def check_pages(self, dialog, tool_name, *, candidate=False):
        review = self.review(dialog)
        pages = {}
        for phase in ("rough", "finish", "rough"):
            self.select_phase(dialog, phase)
            page = review.snapshot.page(review.offset, PAGE_SIZE)
            params = {"operation_id": self.label(dialog, "OperationId"), "phase": phase, "offset": review.offset,
                      "limit": PAGE_SIZE, **self.c.guard()}
            if review.offset:
                params["refresh_hash" if candidate else "plan_hash"] = page["plan_hash"]
            expected = self.tool(tool_name, params)
            if candidate:
                self.assertTrue(expected["would_change"])
                expected = expected["preview"]
            self.assertEqual({k: v for k, v in page.items() if k != "stages"}, expected)
            self.inspect_table(review, page)
            self.assertEqual(page["scope"], relief_job.TWO_TOOL_REFRESH_SCOPE if candidate else relief_job.TWO_TOOL_SAVED_SCOPE)
            self.assertTrue(page["review_only"])
            self.assertFalse(page["machine_ready"] or page["stock_transition_verified"] or page["writes_files"])
            pages[phase] = page
        self.assertEqual(pages["rough"]["plan_hash"], pages["finish"]["plan_hash"])
        self.assertNotEqual(pages["rough"]["steps"][0]["start_mm"], pages["finish"]["steps"][0]["start_mm"])

    def test_confirm_once_then_actual_save_as_and_reopen_mirrored_with_two_frozen_registered_pages(self):
        anchor = (621_137.25, -539_845.625)
        grid, setup, _, _ = geom.fixture(anchor, mirrored=True, inside_high=False)
        self.install(grid)
        marker = self.c.create_line([3, 6], [5, 8], **self.c.guard())["entity_id"]
        self.c.select_entities([marker])
        spec = core.two_tools(setup)
        before = self.state()
        dialog = self.open()
        self.fill(dialog, grid, spec)
        store = self.button(dialog, "Save")
        self.assertFalse(store.isEnabled())
        store.clicked.emit()
        self.assertEqual(self.state(), before)
        self.prepare(dialog).click()
        self.select_phase(dialog, "rough")
        original = self.review(dialog).snapshot.group
        self.assertEqual(self.state(), before)
        real = self.c._solve_bound_two_tool_relief

        def duplicate_in_solver(*args, **kwargs):
            store.clicked.emit()
            return real(*args, **kwargs)

        with patch.object(self.c, "_solve_bound_two_tool_relief", side_effect=duplicate_in_solver) as solver:
            QTest.mouseClick(store, Qt.MouseButton.LeftButton)
            store.clicked.emit()
            solver.assert_called_once()
        self.assertIsNone(self.window._operation_form)
        self.assertIn("另行保存工程文件", self.window.status.text())
        record, = self.c.document.drawing.cam_operations
        self.assertIs(type(record), TwoToolReliefOperation)
        self.assertEqual(record.plan_hash, original.plan_hash)
        self.assertEqual(self.c.document.selection, (marker,))
        self.assertEqual(self.state()[-1], before[-1])
        self.c.undo(**self.c.guard())
        self.assertFalse(self.c.document.drawing.cam_operations)
        self.c.redo(**self.c.guard())
        path = self.workspace / "双刀双相核对.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为").trigger()
        contents = path.read_bytes()
        payload = json.loads(contents)
        self.assertEqual(payload["schema_version"], 17)
        row, = payload["cam_operations"]
        self.assertEqual(set(row), saved._FIELDS)
        self.assertEqual(row["parameters"], spec)
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        self.assertEqual(self.c.document.project_path, path)
        self.assertEqual(self.c.document.drawing.cam_operations, (record,))
        state = self.state()
        with patch.object(self.c, "_solve_bound_two_tool_relief", wraps=real) as count:
            dialog = self.open_saved(record.id)
            self.assertIsNone(self.phase(dialog).currentData())
            self.assertEqual(self.label(dialog, "SavedGrid"), grid.id)
            self.assertIn("已存配方", self.label(dialog, "Binding"))
            self.assertFalse(self.button(dialog, "ApplyRefresh").isEnabled())
            self.assertFalse(self.button(dialog, "Refresh").isEnabled())
            for phase in ("rough", "finish"):
                self.select_phase(dialog, phase)
                review = self.review(dialog)
                review.next.click()
                self.assertEqual(review.offset, PAGE_SIZE)
                self.inspect_table(review, review.snapshot.page(PAGE_SIZE, PAGE_SIZE))
            count.assert_called_once()
        self.check_pages(dialog, saved._READ)
        dialog.hide()
        dialog.open()
        self.assert_cleared(self.review(dialog))
        self.assertIsNone(self.phase(dialog).currentData())
        self.assertFalse(self.phase(dialog).isEnabled())
        self.button(dialog, "LoadSaved").click()
        self.select_phase(dialog, "finish")
        self.assertIsNotNone(self.review(dialog).snapshot)
        self.assertEqual(self.state(), state)
        self.assertEqual(contents, path.read_bytes())
        self.assertEqual(self.window.canvas._cam_paths, ())

    def test_hidden_and_late_finish_or_selection_aba_cannot_store_declared_recipe(self):
        grid, setup, _, _ = geom.fixture(inside_high=False)
        self.install(grid)
        label_id = self.c.create_line([1, 4], [4, 9], **self.c.guard())["entity_id"]
        before = self.state()
        spec = core.two_tools(setup)
        dialog = self.trial(grid, spec)
        save = self.button(dialog, "Save")
        real = self.c._solve_bound_two_tool_relief

        def hidden(*args, **kwargs):
            group = real(*args, **kwargs)
            dialog.hide()
            dialog.open()
            return group

        with patch.object(self.c, "_solve_bound_two_tool_relief", side_effect=hidden) as solve:
            save.click()
            solve.assert_called_once()
        self.check_empty(dialog)
        self.assertEqual(before, self.state())
        self.prepare(dialog).click()
        old_s19 = self.c._relief_finishing_snapshot

        def fail_finish(grid_id, setup_arg, *args, **kwargs):
            if setup_arg["tool"]["tool_id"] == spec["phases"][1]["setup"]["tool"]["tool_id"]:
                raise WorkbenchError("INDEPENDENT_FINISH_FAILED", "后一刀未通过")
            return old_s19(grid_id, setup_arg, *args, **kwargs)

        with patch.object(self.c, "_relief_finishing_snapshot", side_effect=fail_finish) as solve:
            save.click()
            self.assertEqual(solve.call_count, 2)
        self.assertIn("INDEPENDENT_FINISH_FAILED", self.error(dialog))
        self.check_empty(dialog)
        self.assertEqual(before, self.state())

        self.prepare(dialog).click()
        self.c.select_entities([label_id])
        self.c.select_entities([])
        save.clicked.emit()
        self.check_empty(dialog)
        self.assertFalse(self.c.document.drawing.cam_operations)
        self.assertEqual(before[-1], self.state()[-1])

    def test_stale_previews_both_then_reconfirms_original_or_cancels_without_mutation(self):
        grid, setup, _, _ = geom.fixture(inside_high=False)
        self.install(grid)
        draft = self.trial(grid, core.two_tools(setup))
        self.button(draft, "Save").click()
        record, = self.c.document.drawing.cam_operations
        latest = bytearray(grid.elevations)
        latest[:4] = pack("<f", grid.z_range_mm[0] + .125)
        self.install(replace(grid, elevations=bytes(latest)))
        before = self.state()
        real = self.c._refresh_saved_two_tool_relief
        with patch.object(self.c, "_solve_bound_two_tool_relief", side_effect=AssertionError("stale preview opened")):
            dialog = self.open_saved(record.id)
        self.assertIn("采样或基准已变化", self.label(dialog, "SavedStatus"))
        self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
        self.assertFalse(self.button(dialog, "ApplyRefresh").isEnabled())
        self.assert_cleared(self.review(dialog))
        with patch.object(self.c, "_refresh_saved_two_tool_relief", wraps=real) as solve:
            self.button(dialog, "Refresh").click()
            self.assertTrue(self.button(dialog, "ApplyRefresh").isEnabled())
            for phase in ("finish", "rough"):
                self.select_phase(dialog, phase)
                self.review(dialog).next.click()
            solve.assert_called_once()
        self.check_pages(dialog, saved._REFRESH, candidate=True)
        self.assertIn("尚未更新原工序", self.label(dialog, "Binding"))
        self.assertEqual(self.state(), before)

        def hidden(*args, **kwargs):
            result = real(*args, **kwargs)
            dialog.hide()
            dialog.open()
            return result

        apply = self.button(dialog, "ApplyRefresh")
        with patch.object(self.c, "_refresh_saved_two_tool_relief", side_effect=hidden):
            apply.click()
        self.assertEqual(self.state(), before)
        self.assertFalse(apply.isEnabled())
        self.assert_cleared(self.review(dialog))
        self.button(dialog, "Refresh").click()

        def failure(*args, **kwargs):
            real(*args, **kwargs)
            raise WorkbenchError("INDEPENDENT_FINISH_FAILED", "重算后一相未通过")

        with patch.object(self.c, "_refresh_saved_two_tool_relief", side_effect=failure):
            apply.click()
        self.assertIn("INDEPENDENT_FINISH_FAILED", self.error(dialog))
        self.assertFalse(apply.isEnabled())
        self.assertEqual(self.state(), before)
        self.button(dialog, "Refresh").click()
        QTest.mouseClick(apply, Qt.MouseButton.LeftButton)
        apply.clicked.emit()
        self.assertIsNone(self.window._operation_form)
        self.assertIn("已更新原双刀复核项", self.window.status.text())
        updated, = self.c.document.drawing.cam_operations
        self.assertEqual(replace(updated, source_hash=record.source_hash), record)
        self.assertNotEqual(updated.source_hash, record.source_hash)
        self.assertEqual(self.state()[-1], before[-1])
        dialog = self.open_saved(record.id)
        self.assertFalse(self.button(dialog, "Refresh").isEnabled())
        self.assertFalse(self.button(dialog, "ApplyRefresh").isEnabled())

    def test_disabled_and_missing_original_reopen_without_path_or_recalc(self):
        grid, setup, _, _ = geom.fixture(inside_high=False)
        self.install(grid)
        self.button(self.trial(grid, core.two_tools(setup)), "Save").click()
        record, = self.c.document.drawing.cam_operations
        self.tool("cam_set_enabled", dict(operation_id=record.id, enabled=False, **self.c.guard()))
        with patch.object(self.c, "_solve_bound_two_tool_relief", side_effect=AssertionError("no eligible source")):
            for state in ("停用", "缺失"):
                if state == "缺失":
                    self.tool("cam_set_enabled", dict(operation_id=record.id, enabled=True, **self.c.guard()))
                    self.install()
                dialog = self.open_saved(record.id)
                self.assertIn(state, self.label(dialog, "SavedStatus"))
                for suffix in ("ApplyRefresh", "Refresh", "LoadSaved"):
                    self.assertFalse(self.button(dialog, suffix).isEnabled())
                self.assert_cleared(self.review(dialog))
                dialog.reject()


if __name__ == "__main__":
    unittest.main()
