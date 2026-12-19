"""Copy only the current verified v20 setup, never its motion or a commit ticket."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QComboBox, QLabel
from shiboken6 import isValid

from engraving import relief_job
import test_s20_relief_bounds_hint as bounds
import test_s21_saved_rough_ball_relief_desktop as gui


class SavedSetupDraftDesktopTests(unittest.TestCase):
    fixture = gui.SavedRoughBallDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()
        cls.application = cls.fixture.application

    setUp, close_window, action = fixture.setUp, fixture.close_window, fixture.action
    install, state = fixture.install, fixture.state
    control, review = staticmethod(fixture.control), staticmethod(fixture.review)
    label, input, phase, tabs = fixture.label, fixture.input, fixture.phase, fixture.tabs
    button, open_saved, prepare, empty = fixture.button, fixture.open_saved, fixture.prepare, fixture.empty
    assert_cleared = fixture.assert_cleared
    error = staticmethod(fixture.error)

    def create(self):
        grid = bounds.synthetic_grid((640000., -710000.))
        twin = replace(grid, id="same-name-and-size-but-wrong-id")
        self.install(twin, grid)
        spec = bounds.settings([-0.25, 0.125, 7.749999999883585, 8.124999999883585],
                               (640000.25, -710000.125))
        requests = self.c.guard() | {"grid_id": grid.id, "spec": spec}
        page = self.c.preview_relief_process_rough_ball_finish(**requests, phase="finish", limit=1)
        self.c.cam_commit_relief_process_rough_ball_finish(
            **requests, plan_hash=page["plan_hash"], request_id="original-synthetic-recipe")
        return grid, spec, self.c.document.drawing.cam_operations[0]

    def read(self, record):
        dialog = self.open_saved(record.id)
        copy = self.button(dialog, "CopyDraft")
        self.assertFalse(copy.isEnabled())
        copy.clicked.emit()
        self.assertIs(self.window._operation_form, dialog)
        self.button(dialog, "LoadSaved").click()
        self.assertEqual(self.error(dialog), "")
        self.assertTrue(copy.isEnabled())
        return dialog, copy

    def test_saved_project_reopens_to_explicit_editable_draft_then_manual_new_confirmation(self):
        grid, spec, original = self.create()
        path = self.root / "synthetic-duplicate-name-v20.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        before_bytes = path.read_bytes()
        self.assertEqual(json.loads(before_bytes)["schema_version"], 20)
        self.c.open_project(path, **self.c.guard())
        before = self.state()
        source, copy = self.read(original)
        self.assertEqual(self.state(), before)
        with (patch.object(self.c, "_relief_rough_ball_snapshot",
                           side_effect=AssertionError("copy must not solve")) as solve,
              patch.object(self.c, "_confirm_rough_ball_relief_recipe",
                           side_effect=AssertionError("copy must not confirm")) as confirm):
            copy.click()
            solve.assert_not_called()
            confirm.assert_not_called()
        draft = self.window._operation_form
        self.assertIsNot(draft, source)
        self.assertEqual(draft.objectName(), "reliefRoughBallDialog")
        self.assertIn("原复核项不会更改", self.control(draft, QLabel, "DraftNotice").text())
        self.assertEqual(self.tabs(draft).currentIndex(), 0)
        self.assertEqual(self.control(draft, QComboBox, "Grid").currentData(), grid.id)
        self.assertEqual(self.input(draft, "Right").text(), str(spec["phases"][0]["setup"]["bounds_work_mm"][2]))
        self.assertEqual(self.input(draft, "OriginX").text(), "640000.25")
        self.assertFalse(self.input(draft, "Right").isReadOnly())
        self.empty(draft)
        confirm = self.button(draft, "Save")
        self.assertFalse(confirm.isEnabled())
        confirm.clicked.emit()
        if isValid(copy):
            copy.clicked.emit()
        self.assertIs(self.window._operation_form, draft)
        self.assertEqual(self.state(), before)
        self.assertEqual(path.read_bytes(), before_bytes)

        self.input(draft, "FinishStageId").setText("different-finish-stage")
        expected = json.loads(json.dumps(spec))
        expected["phases"][1]["stage"]["stage_id"] = "different-finish-stage"
        with patch.object(self.c, "_relief_rough_ball_snapshot",
                          wraps=self.c._relief_rough_ball_snapshot) as solver:
            self.prepare(draft).click()
            solver.assert_called_once_with(grid.id, expected, **self.c.guard())
        self.assertEqual(self.error(draft), "")
        self.assertTrue(confirm.isEnabled())
        self.assertEqual(self.state(), before)
        confirm.click()
        first, second = self.c.document.drawing.cam_operations
        self.assertEqual(first, original)
        self.assertNotEqual(second.id, first.id)
        self.assertNotEqual(second.request_id, first.request_id)
        self.assertEqual(second.grid_id, first.grid_id)
        self.assertEqual(second.settings_json, relief_job.rough_ball_settings_json(expected))
        self.assertEqual(path.read_bytes(), before_bytes)
        self.c.save_current_project()
        self.c.open_project(path, **self.c.guard())
        self.assertEqual(self.c.document.drawing.cam_operations, (first, second))

    def test_close_or_hide_retires_copy_then_fresh_read_can_create_cancelled_draft(self):
        _, _, original = self.create()
        before = self.state()
        dialog, copy = self.read(original)
        dialog.hide()
        dialog.show()
        self.assertFalse(copy.isEnabled())
        copy.clicked.emit()
        self.assertIs(self.window._operation_form, dialog)
        self.button(dialog, "LoadSaved").click()
        self.assertTrue(copy.isEnabled())
        copy.click()
        draft = self.window._operation_form
        self.assertIsNot(draft, dialog)
        draft.reject()
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.state(), before)
        self.read(original)

    def test_disabled_and_refresh_only_reviews_never_enable_copy(self):
        grid, _, original = self.create()
        self.c.cam_set_enabled(original.id, False, **self.c.guard())
        dialog = self.open_saved(original.id)
        self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
        self.assertFalse(self.button(dialog, "CopyDraft").isEnabled())
        self.button(dialog, "CopyDraft").clicked.emit()
        self.assertIs(self.window._operation_form, dialog)
        dialog.reject()
        self.c.cam_set_enabled(original.id, True, **self.c.guard())
        self.install(replace(grid, z_datum_mm=2.))
        before = self.state()
        stale = self.open_saved(original.id)
        self.assertFalse(self.button(stale, "LoadSaved").isEnabled())
        self.assertTrue(self.button(stale, "Refresh").isEnabled())
        self.button(stale, "Refresh").click()
        self.assertEqual(self.error(stale), "")
        self.assertTrue(self.button(stale, "ApplyRefresh").isEnabled())
        self.assertFalse(self.button(stale, "CopyDraft").isEnabled())
        self.button(stale, "CopyDraft").clicked.emit()
        self.assertIs(self.window._operation_form, stale)
        self.assertEqual(self.state(), before)

    def test_copy_aborts_on_selection_aba_even_during_transition_to_the_new_form(self):
        _, _, original = self.create()
        other = self.c.create_line([2, 1], [4, 2], **self.c.guard())["entity_id"]
        self.c.select_entities([])
        before = self.state()
        saved, copy = self.read(original)
        make_form = self.window._command_form

        def switched(title):
            made = make_form(title)
            self.c.select_entities([other])
            self.c.select_entities([])
            return made

        with (patch.object(self.window, "_command_form", side_effect=switched),
              patch.object(self.c, "_relief_rough_ball_snapshot", side_effect=AssertionError("no solve on copy"))):
            copy.click()
        self.assertIsNone(self.window._operation_form)
        self.assertTrue(not isValid(saved) or not saved.isVisible())
        after = self.state()
        self.assertEqual(after[:3], before[:3])
        self.assertGreater(after[3], before[3])
        self.assertEqual(after[4:], before[4:])
