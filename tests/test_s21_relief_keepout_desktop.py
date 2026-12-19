"""Real S21 v16 desktop confirmation, saved pages and separate source rebind."""

from dataclasses import replace
import json
from struct import pack
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from engraving import relief_job
from engraving.document import KeepoutReliefOperation
from engraving.relief_process_panel import PAGE_SIZE, ProcessReview, SAVED_KEEPOUT_TITLE
import test_s19_s20_relief_keepout_desktop as views
import test_s21_saved_rectangular_keepout_relief as archive

_CASES = (((0., 0.), False), ((-517_231.375, 497_110.625), True))


class SavedKeepoutDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        views.ReliefKeepoutDesktopTests.setUpClass()
        cls.application = views.ReliefKeepoutDesktopTests.application

    ui = views.ReliefKeepoutDesktopTests
    setUp = ui.setUp
    close_window = ui.close_window
    install = ui.install
    action = ui.action
    inspect_table = ui.inspect_table
    state = ui.state
    state_of = ui.state_of
    widget = ui.widget
    entry = ui.entry
    control = ui.control
    label = ui.label
    open = ui.open
    prepare = ui.prepare
    select = ui.select
    fill = ui.fill
    error = ui.error
    tool = archive.SavedRectangularKeepoutTests.tool

    def reset_assertions(self, dialog, *, process):
        review = self.review(dialog)
        self.assertIsNone(review.snapshot)
        self.assertEqual(review.table.rowCount(), 0)
        self.assertTrue(review.keepout_panel.isHidden())
        self.assertIsNone(review.keepout_plot.snapshot)
        self.assertFalse(review.keepout_plot._keepout or review.keepout_plot._cuts)
        self.assertFalse(review.keepout_witness.isEnabled())

    def button(self, dialog, name):
        return self.control(dialog, QPushButton, name)

    def click(self, button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def review(self, dialog):
        return self.control(dialog, ProcessReview, "Review")

    def trial(self, grid, setup, keepout):
        dialog = self.open(process=True)
        self.prepare(dialog, grid, archive.process(setup), process=True)
        self.assertFalse(self.button(dialog, "SaveKeepout").isEnabled())
        self.fill(dialog, keepout, process=True)
        self.click(self.button(dialog, "Preview"))
        self.assertEqual(self.error(dialog), "")
        self.assertIsNotNone(self.review(dialog).snapshot)
        return dialog

    def choose(self, oid, *, during_chooser=None):
        def pick(_parent, _title, _label, choices, *, editable):
            self.assertFalse(editable)
            selected = next(item for item in choices if oid[:8] in item)
            self.assertIn("矩形保留框浮雕粗精配方", selected)
            if during_chooser:
                during_chooser()
            return selected, True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=pick),
              patch("engraving.desktop.open_saved_relief_process", side_effect=AssertionError("rectangular fallback")),
              patch("engraving.desktop.open_saved_l_relief_process", side_effect=AssertionError("L fallback")),
              patch.object(self.window, "_make_cam_panel", side_effect=AssertionError("planar fallback"))):
            self.action("查看保存的工序…").trigger()
        return self.window._operation_form

    def saved(self, oid):
        dialog = self.choose(oid)
        self.assertEqual(dialog.windowTitle(), SAVED_KEEPOUT_TITLE)
        self.assertEqual(self.label(dialog, "OperationId"), oid)
        return dialog

    def core_create(self, grid, setup, keepout, tag):
        args = dict(grid_id=grid.id, spec=archive.process(setup), keepout_work_mm=keepout, **self.c.guard())
        trial = self.tool(archive._PREVIEW, args | {"limit": 1})
        return self.tool(archive._CONFIRM, args | {"plan_hash": trial["plan_hash"], "request_id": tag})["operation_id"]

    def assert_layer_evidence(self, review, page):
        frozen = review.snapshot
        process = getattr(frozen, "preview", frozen)
        self.assertEqual(review.keepout_plot._keepout, tuple(page["setup"]["keepout_work_mm"]))
        self.assertFalse(review.keepout_plot._cuts)
        self.assertFalse(review.keepout_witness.isEnabled())
        self.assertTrue(any(step.line.start_mm[2] != step.line.end_mm[2] and step.line.motion == "cut"
                            for step in process.steps))
        for stage in page["stages"]:
            layer = stage["layers"][-1]
            first = layer["first_step_index"]
            review.layers.setCurrentIndex(review.layers.findData(first))
            actions = process.steps[first:first + layer["step_count"]]
            actual_cut_indices = {first + offset for offset, step in enumerate(actions) if step.line.motion == "cut"}
            self.assertEqual({i for i, _ in review.keepout_plot._cuts}, actual_cut_indices)
            self.assertEqual(review.keepout_witness.count(), 5)
            for side, source in page["source_keepout_witness_action_indices"].items():
                wanted = first + len(actions) - len(process.source.steps) + source
                self.assertIn(wanted, actual_cut_indices)
                index = review.keepout_witness.findData(wanted)
                self.assertGreater(index, 0, side)
                review.keepout_witness.setCurrentIndex(index)
                self.assertEqual(review.offset, wanted // PAGE_SIZE * PAGE_SIZE)
                self.assertEqual(review.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), wanted)
                text = review.keepout_detail.text()
                self.assertIn(f"S19 来源动作 {source + 1}", text)
                self.assertIn(", ".join(map(str, process.steps[wanted].line.end_mm)), text)

    def test_explicit_memory_save_then_actual_save_as_reopen_and_registered_pages_with_original_witnesses(self):
        cases = [(replace(grid, id=f"independent-grid-{i}"), setup, keepout)
                 for i, (anchor, mirror) in enumerate(_CASES)
                 for grid, setup, keepout, _ in [archive.fixture(anchor, mirrored=mirror)]]
        self.install(*(grid for grid, _, _ in cases))
        line = self.c.create_line((3., 8.), (17., 19.), **self.c.guard())["entity_id"]
        self.c.select_entities([line])
        files = self.state()[-1]
        committed = []
        for grid, setup, keepout in cases:
            before, guard = self.state(), self.c.guard()
            dialog = self.trial(grid, setup, keepout)
            actual = self.review(dialog).snapshot
            page = self.tool(archive._PREVIEW, dict(grid_id=grid.id, spec=archive.process(setup),
                keepout_work_mm=keepout, **guard, limit=PAGE_SIZE))
            self.assertEqual(actual.page(0, PAGE_SIZE), page)
            self.assertEqual(self.state(), before)
            control = self.button(dialog, "SaveKeepout")
            self.assertTrue(control.isEnabled() and control.isVisible())
            with patch.object(self.c, "_confirm_keepout_relief_recipe",
                              wraps=self.c._confirm_keepout_relief_recipe) as confirm:
                for wrong in ("Save", "SaveL"):
                    self.assertTrue(self.button(dialog, wrong).isHidden())
                    self.button(dialog, wrong).clicked.emit()
                confirm.assert_not_called()
                self.click(control)
                control.clicked.emit()
                confirm.assert_called_once()
            self.assertEqual(confirm.call_args.args, (grid.id, archive.process(setup), keepout))
            self.assertEqual(confirm.call_args.kwargs["plan_hash"], page["plan_hash"])
            self.assertEqual(self.c.document.revision, guard["expected_revision"] + 1)
            self.assertEqual(self.c.document.selection, (line,))
            self.assertEqual(self.state()[-1], files)
            self.assertIn("请另行保存", self.window.status.text())
            entry = self.c.cam_list(self.c.document.id)["operations"][-1]
            self.assertEqual(entry["kind"], relief_job.KEEP_OUT_KIND)
            committed.append((entry["operation_id"], grid, keepout, page))
        self.c.undo(**self.c.guard())
        self.assertEqual(len(self.c.document.drawing.cam_operations), 1)
        self.c.redo(**self.c.guard())
        self.assertEqual([op.id for op in self.c.document.drawing.cam_operations], [row[0] for row in committed])

        path = self.root / "保留框工程.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为").trigger()
        native = json.loads(path.read_bytes())
        self.assertEqual(native["schema_version"], 16)
        for row in native["cam_operations"]:
            self.assertEqual(set(row), archive._ARCHIVE_FIELDS)
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        self.assertEqual(self.c.document.project_path, path)
        self.assertEqual(self.c.document.revision, 0)
        before = self.state()

        for oid, grid, keepout, original in committed:
            with patch.object(self.c, "_read_saved_relief_snapshot",
                              wraps=self.c._read_saved_relief_snapshot) as read:
                dialog = self.saved(oid)
                view = self.review(dialog)
                frozen = view.snapshot
                self.assertEqual(frozen.scope, relief_job.KEEP_OUT_SAVED_SCOPE)
                self.assertEqual(self.label(dialog, "SavedGrid"), grid.id)
                self.assertEqual(self.label(dialog, "SavedKeepout"), ", ".join(map(str, keepout)))
                self.assertIn("已存矩形保留框工序", view.summary.text())
                self.assertIn("已存工序读取摘要", view.summary.toolTip())
                self.assertFalse(self.button(dialog, "Apply").isEnabled())
                read.assert_called_once_with(oid, **self.c.guard(), expected_type=KeepoutReliefOperation)
                start = frozen.page(0, PAGE_SIZE)
                self.assertEqual(start["steps"], original["steps"])
                self.assert_layer_evidence(view, start)
                later = frozen.page(view.offset, PAGE_SIZE)
                self.inspect_table(view, later)
                read.assert_called_once()
            self.assertEqual(self.tool(archive._READ, dict(operation_id=oid, **self.c.guard(), limit=PAGE_SIZE)), start)
            self.assertEqual(self.tool(archive._READ, dict(operation_id=oid, **self.c.guard(), limit=PAGE_SIZE,
                offset=later["offset"], plan_hash=start["plan_hash"])), later)
            dialog.reject()
            self.reset_assertions(dialog, process=True)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas._cam_paths, ())

    def test_stale_read_only_candidate_exact_guard_never_reuses_late_or_ignored_confirm(self):
        grid, setup, keepout, values = archive.fixture()
        self.install(grid)
        oid = self.core_create(grid, setup, keepout, "grid-refresh")
        path = self.root / "already-saved.cad.json"
        self.tool("save_project_as", self.c.guard() | {"path": path.name})
        values[4 * grid.nx + 2] -= .125
        updated = replace(grid, elevations=pack(f"<{len(values)}f", *values))
        self.install(updated)
        guard, before = self.c.guard(), self.state()
        dialog = self.saved(oid)
        view = self.review(dialog)
        load, recalc, apply = (self.button(dialog, name) for name in ("LoadSaved", "Refresh", "Apply"))
        self.assertIn("已过期", self.label(dialog, "SavedStatus"))
        self.assertIsNone(view.snapshot)
        self.assertFalse(load.isEnabled())
        self.assertTrue(recalc.isEnabled())
        apply.clicked.emit()
        actual = self.tool(archive._REVIEW, dict(operation_id=oid, **guard))
        probe = self.c._refresh_saved_relief(oid, None, **guard, expected_type=KeepoutReliefOperation)
        with patch.object(self.c, "_refresh_saved_relief", return_value=(*probe[:-1], "0" * 64)):
            self.click(recalc)
            self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
            self.assertFalse(apply.isEnabled())
            self.reset_assertions(dialog, process=True)
        with patch.object(self.c, "_refresh_saved_relief", return_value=probe) as once:
            self.click(recalc)
            self.assertTrue(apply.isEnabled())
            self.assertIn("尚未更新", self.label(dialog, "SavedStatus"))
            self.assertEqual(view.snapshot.page(0, 50), actual["preview"])
            self.assert_layer_evidence(view, view.snapshot.page(0, PAGE_SIZE))
            once.assert_called_once()
        self.assertEqual(self.state(), before)

        def late(*args, **kwargs):
            dialog.hide()
            dialog.show()
            apply.clicked.emit()
            return probe
        # An authentic refresh reply is no longer accepted after visibility ABA *inside* the confirmation recheck.
        with patch.object(self.c, "_refresh_saved_relief", side_effect=late) as attempt:
            self.click(apply)
            attempt.assert_called_once()
        self.assertEqual(self.state(), before)
        self.assertFalse(apply.isEnabled())
        self.reset_assertions(dialog, process=True)
        self.click(recalc)
        self.assertTrue(apply.isEnabled())
        with patch.object(self.c, "_confirm_keepout_relief_refresh",
                          wraps=self.c._confirm_keepout_relief_refresh) as confirmed:
            self.click(apply)
            apply.clicked.emit()
            confirmed.assert_called_once()
        self.assertEqual(confirmed.call_args.kwargs["refresh_hash"], actual["refresh_hash"])
        self.assertEqual(self.state()[-1], before[-1])
        self.assertFalse(self.c.cam_get(self.c.document.id, oid)["stale"])
        self.c.undo(**self.c.guard())
        self.assertTrue(self.c.cam_get(self.c.document.id, oid)["stale"])
        self.c.redo(**self.c.guard())
        dialog = self.saved(oid)
        view = self.review(dialog)
        self.assertEqual(view.snapshot.page(0, PAGE_SIZE)["steps"], actual["preview"]["steps"][:PAGE_SIZE])
        dialog.reject()

    def test_late_save_abort_selection_aba_disabled_missing_and_failed_saved_recheck(self):
        grid, setup, keepout, _ = archive.fixture()
        self.install(grid)
        obj = self.c.create_line((2., 3.), (4., 5.), **self.c.guard())["entity_id"]
        initial = self.state()
        dialog = self.trial(grid, setup, keepout)
        save = self.button(dialog, "SaveKeepout")
        solve = self.c._solve_bound_keepout_recipe

        def late(*args, **kwargs):
            verified = solve(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return verified

        with patch.object(self.c, "_solve_bound_keepout_recipe", side_effect=late):
            self.click(save)
        self.assertEqual(self.state(), initial)
        self.assertFalse(save.isEnabled())
        self.reset_assertions(dialog, process=True)
        self.click(self.button(dialog, "Preview"))
        top = self.entry(dialog, "KeepoutTop")
        top.setText("8")
        top.setText(str(keepout[-1]))
        save.clicked.emit()
        self.assertEqual(self.state(), initial)
        self.assertFalse(save.isEnabled())
        dialog.reject()

        oid = self.core_create(grid, setup, keepout, "stale-and-disabled")
        def selection_aba():
            self.c.select_entities([obj])
            self.c.select_entities([])
        with patch.object(self.c, "_read_saved_relief_snapshot", side_effect=AssertionError("retired chooser")):
            self.assertIsNone(self.choose(oid, during_chooser=selection_aba))
        dialog = self.saved(oid)
        view = self.review(dialog)
        snapshot = view.snapshot
        dialog.reject()
        different = [keepout[0] + .0625, *keepout[1:]]
        process = self.c._relief_process_keepout_snapshot(grid.id, archive.process(setup), different, **self.c.guard())
        operation = self.c.document.drawing.cam_operations[0]
        foreign = replace(snapshot, preview=process, plan_hash=relief_job.saved_plan_identity(
            operation, process.plan_hash, relief_job.KEEP_OUT_SAVED_SCOPE))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=foreign):
            refused = self.saved(oid)
            self.assertIn("PREVIEW_MISMATCH", self.error(refused))
            self.reset_assertions(refused, process=True)
            refused.reject()
        dialog = self.saved(oid)
        view = self.review(dialog)
        actual = type(snapshot).page
        with patch.object(type(snapshot), "page", lambda frozen, offset, limit: actual(frozen, offset, limit)
                          | {"setup": frozen.preview.source.parameters | {"keepout_work_mm": [0., 1., 2., 3.]}}):
            self.click(view.next)
        self.assertIsNone(view.snapshot)
        self.assertIn("PREVIEW_MISMATCH", view.summary.text())
        self.assertFalse(view.keepout_panel.isVisible())
        self.assertEqual(view.table.rowCount(), 0)
        dialog.reject()

        self.c.cam_set_enabled(oid, False, **self.c.guard())
        with patch.object(self.c, "_relief_process_keepout_snapshot", side_effect=AssertionError("disabled")):
            disabled = self.saved(oid)
            self.assertIn("已停用", self.label(disabled, "SavedStatus"))
            for key in ("LoadSaved", "Refresh", "Apply"):
                button = self.button(disabled, key)
                self.assertFalse(button.isEnabled())
                button.clicked.emit()
            self.assertIsNone(self.review(disabled).snapshot)
            disabled.reject()
        self.c.cam_set_enabled(oid, True, **self.c.guard())
        self.install()
        missing = self.saved(oid)
        self.assertIn("缺失", self.label(missing, "SavedStatus"))
        self.assertFalse(self.button(missing, "Refresh").isEnabled())
        missing.reject()
        invalid, _, _, _ = archive.fixture(late_bad=True)
        self.install(invalid)
        stale = self.saved(oid)
        self.click(self.button(stale, "Refresh"))
        self.assertIn("RELIEF_FINISHING_Z_RANGE", self.error(stale))
        self.assertFalse(self.button(stale, "Apply").isEnabled())
        self.reset_assertions(stale, process=True)
        self.assertEqual(self.state()[-1], initial[-1])
        stale.reject()


if __name__ == "__main__":
    unittest.main()
