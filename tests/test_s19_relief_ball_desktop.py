"""Exercise the published S19 ball entry through Qt and the actual MCP registration."""

from dataclasses import replace
from unittest.mock import patch
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea, QTableWidget

from engraving import relief_ball_finishing as ball
from engraving.relief_ball_panel import MENU_TITLE, PAGE_SIZE
import test_s19_relief_ball_finishing as synthetic
import test_s19_residual_desktop as legacy
import test_s22_l_relief_playback as registered


class S19BallDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        legacy.S19ResidualDesktopTests.setUpClass()
        cls.app = legacy.S19ResidualDesktopTests.app

    setUp = legacy.S19ResidualDesktopTests.setUp
    tear_down_window = legacy.S19ResidualDesktopTests.tear_down_window
    action = legacy.S19ResidualDesktopTests.action
    install = legacy.S19ResidualDesktopTests.install
    read = registered.S22LReliefPlaybackTests.call

    @property
    def c(self):
        return self.window.commands

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, doc._index,
                tuple(doc._history), sorted((p.name, p.read_bytes()) for p in self.root.iterdir()))

    def open_ball(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "reliefBallDialog")
        self.assertTrue(dialog.isVisible())
        return dialog

    def fill(self, dialog, grid, spec):
        picker = self.widget(dialog, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData(grid.id))
        for key, value in legacy.field_values(spec).items():
            self.widget(dialog, QLineEdit, key).setText(str(value))

    @staticmethod
    def widget(dialog, type_, suffix):
        control = dialog.findChild(type_, "reliefBall" + suffix)
        if control is None:
            raise AssertionError("missing reliefBall" + suffix)
        return control

    def click(self, dialog, name="Preview"):
        QTest.mouseClick(self.widget(dialog, QPushButton, name), Qt.MouseButton.LeftButton)

    def empty(self, dialog):
        self.assertEqual(self.widget(dialog, QTableWidget, "Actions").rowCount(), 0)
        summary = self.widget(dialog, QLabel, "Summary")
        self.assertEqual(summary.text(), "")
        self.assertEqual(summary.toolTip(), "")
        self.assertEqual(self.widget(dialog, QLabel, "Page").text(), "")
        self.assertFalse(self.widget(dialog, QPushButton, "Next").isEnabled())

    def check_page(self, dialog, report):
        self.assertIn(report["plan_hash"], self.widget(dialog, QLabel, "Summary").toolTip())
        self.assertIn(report["boundary_id"], self.widget(dialog, QLabel, "Summary").toolTip())
        self.assertIn("名义球面间隙上界", self.widget(dialog, QLabel, "Summary").text())
        table = self.widget(dialog, QTableWidget, "Actions")
        self.assertEqual(table.rowCount(), len(report["steps"]))
        for row, step in enumerate(report["steps"]):
            actual = [table.item(row, i).text() for i in range(7)]
            self.assertEqual(actual[0], str(step["index"]+1))
            self.assertEqual(actual[3:5], [", ".join(map(str, step[k])) for k in ("start_mm", "end_mm")])
            if step["motion"] == "cut":
                self.assertEqual(actual[1], "实际扫描切段")
                self.assertEqual(actual[5:], [str(step[k]) for k in ("ball_tip_floor_mm", "nominal_ball_gap_upper_mm")])
            else:
                if step["motion"] == "connect":
                    self.assertEqual(actual[1], "虚拟横移（非切削）")
                self.assertEqual(actual[5:], ["—", "—"])

    def test_blank_deliberate_actual_menu_then_real_math_registry_and_frozen_near_far_all_pages(self):
        for shift, mirrored in (((0., 0.), False), (synthetic._FAR, True)):
            with self.subTest(shift=shift):
                grid, spec = synthetic.fixture(shift, mirrored=mirrored, crest=True)
                self.install(grid)
                line = self.c.create_line([20., 30.], [22., 33.], **self.c.guard())["entity_id"]
                self.c.select_entities([line])
                before = self.state()
                dialog = self.open_ball()
                dialog.resize(560, 408)
                self.app.processEvents()
                scroll = self.widget(dialog, QScrollArea, "Inputs")
                self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
                self.assertTrue(self.widget(dialog, QPushButton, "Preview").isVisible())
                self.assertIsNone(self.widget(dialog, QComboBox, "Grid").currentData())
                self.assertTrue(all(not field.text() for field in dialog.findChildren(QLineEdit)))
                self.assertIn("不是实际剩料", self.widget(dialog, QLabel, "Scope").text())
                self.empty(dialog)
                self.click(dialog)
                self.assertIn("请明确选择", dialog.findChild(QLabel, "error").text())
                self.fill(dialog, grid, spec)
                args = self.c.guard() | {"grid_id": grid.id, "spec": spec, "limit": PAGE_SIZE}
                page = self.read(synthetic._ENTRY, args)
                saw_connect = saw_ramp = False
                actual_solver = self.c._relief_finishing_ball_snapshot
                with (patch.object(self.c, "_relief_finishing_ball_snapshot", wraps=actual_solver) as solver,
                      patch.object(self.c, "_relief_finishing_snapshot", side_effect=AssertionError("not flat"))):
                    self.click(dialog)
                    solver.assert_called_once_with(grid.id, spec, **self.c.guard())
                    while True:
                        self.check_page(dialog, page)
                        saw_connect |= any(step["motion"] == "connect" for step in page["steps"])
                        saw_ramp |= any(step["motion"] == "cut" and step["start_mm"][2] != step["end_mm"][2]
                                        for step in page["steps"])
                        if page["next_offset"] is None:
                            break
                        self.click(dialog, "Next")
                        # Compute the independent registered page without
                        # counting its own explicit solve toward Qt's cache.
                        with patch.object(self.c, "_relief_finishing_ball_snapshot", actual_solver):
                            page = self.read(synthetic._ENTRY, args | {"offset": page["next_offset"],
                                                                      "plan_hash": page["plan_hash"]})
                    self.click(dialog, "Previous")
                    self.assertTrue(self.widget(dialog, QPushButton, "Next").isEnabled())
                    self.assertEqual(solver.call_count, 1)
                self.assertTrue(saw_connect and saw_ramp)
                self.assertFalse(self.widget(dialog, QTableWidget, "Actions").editTriggers())
                self.assertEqual(self.state(), before)
                dialog.close()
                self.app.processEvents()

    def test_wrong_rows_late_input_change_and_hide_clear_any_old_page_even_when_changed_back(self):
        grid, spec = synthetic.fixture()
        self.install(grid)
        dialog = self.open_ball()
        self.fill(dialog, grid, spec)
        before = self.state()
        self.click(dialog)
        self.assertTrue(self.widget(dialog, QPushButton, "Next").isEnabled())
        real_page = ball.BallPreview.page

        def bad(snapshot, offset, limit):
            genuine = real_page(snapshot, offset, limit)
            genuine["steps"][0]["end_mm"][2] += .375   # Provenance/hash otherwise look right.
            return genuine

        with patch.object(ball.BallPreview, "page", bad):
            self.click(dialog, "Next")
        self.empty(dialog)
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())
        diameter = self.widget(dialog, QLineEdit, "Diameter")
        self.click(dialog)

        def input_aba(snapshot, offset, limit):
            diameter.setText("1.5")
            diameter.setText(str(spec["tool"]["diameter_mm"]))
            return real_page(snapshot, offset, limit)

        with patch.object(ball.BallPreview, "page", input_aba):
            self.click(dialog, "Next")
        self.empty(dialog)
        self.click(dialog)
        self.assertTrue(self.widget(dialog, QPushButton, "Next").isEnabled())
        frozen_solve = self.c._relief_finishing_ball_snapshot

        def solve_then_hide(*args, **kwargs):
            snapshot = frozen_solve(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return snapshot

        with patch.object(self.c, "_relief_finishing_ball_snapshot", side_effect=solve_then_hide):
            self.click(dialog)
        self.empty(dialog)
        self.assertTrue(self.widget(dialog, QPushButton, "Preview").isEnabled())
        self.click(dialog)
        self.assertGreater(self.widget(dialog, QTableWidget, "Actions").rowCount(), 0)
        dialog.showMinimized()
        self.app.processEvents()
        dialog.showNormal()
        self.app.processEvents()
        self.empty(dialog)
        self.assertEqual(self.state(), before)

    def test_wrong_snapshot_grid_selection_epoch_and_other_real_form_distinct(self):
        grid, spec = synthetic.fixture()
        other = replace(grid, id="independent-grid", name="另一个原网格")
        self.install(grid, other)
        line = self.c.create_line([11., 21.], [12., 22.], **self.c.guard())["entity_id"]
        dialog = self.open_ball()
        self.fill(dialog, grid, spec)
        wrong = self.c._relief_finishing_ball_snapshot(other.id, spec, **self.c.guard())
        with patch.object(self.c, "_relief_finishing_ball_snapshot", return_value=wrong):
            self.click(dialog)
        self.empty(dialog)
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())
        self.click(dialog)
        picker = self.widget(dialog, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData(other.id))
        picker.setCurrentIndex(picker.findData(grid.id))
        self.empty(dialog)
        self.click(dialog)
        self.c.select_entities([line])
        self.c.select_entities([])
        self.app.processEvents()
        self.empty(dialog)
        self.click(dialog)
        self.empty(dialog)

        flat = spec | {"tool": spec["tool"] | {"kind": "flat_end"}}
        other_form = legacy.S19ResidualDesktopTests.open(self)
        legacy.S19ResidualDesktopTests.populate(self, other_form, grid, flat)
        legacy.S19ResidualDesktopTests.preview(other_form).click()
        snapshot = legacy.S19ResidualDesktopTests.plot(other_form).snapshot
        self.assertEqual(snapshot.parameters["tool"]["kind"], "flat_end")
        self.assertTrue(any(step.residual_upper_mm is not None for step in snapshot.steps if step.motion == "cut"))
        self.assertEqual(list(self.root.iterdir()), [])

    entry = staticmethod(legacy.S19ResidualDesktopTests.entry)


if __name__ == "__main__":
    unittest.main()
