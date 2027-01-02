"""The real S20 menu and immutable desktop rows agree with registered MCP."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea

from engraving.relief_process_panel import PAGE_SIZE
from engraving.relief_rough_ball import RoughBallReview
from engraving.relief_rough_ball_panel import DIALOG_TITLE, MENU_TITLE
import test_s19_relief_ball_finishing as ball
import test_s20_relief_rough_ball as core
import test_s20_two_tool_relief_desktop as old

_PREFIX = "reliefRoughBall"


class RoughBallDesktopTests(unittest.TestCase):
    helpers = old.TwoToolDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.helpers.setUpClass()
        cls.application = cls.helpers.application

    setUp, close_window, action = helpers.setUp, helpers.close_window, helpers.action
    install, state, tool = helpers.install, helpers.state, helpers.tool
    input, label, tabs, phase = helpers.input, helpers.label, helpers.tabs, helpers.phase
    prepare, select_phase, fill = helpers.prepare, helpers.select_phase, helpers.fill
    review = staticmethod(helpers.review)
    assert_cleared = helpers.assert_cleared

    @staticmethod
    def control(dialog, cls, suffix):
        return dialog.findChild(cls, _PREFIX + suffix)

    def open(self):
        action = self.action(MENU_TITLE)
        self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.application.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        self.assertEqual(dialog.objectName(), _PREFIX + "Dialog")
        return dialog

    def empty(self, dialog):
        self.assert_cleared(self.review(dialog))
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.assertFalse(self.phase(dialog).isEnabled())
        self.assertEqual(self.label(dialog, "Binding"), "")
        self.assertEqual(self.control(dialog, QLabel, "Binding").toolTip(), "")
        self.assertEqual(self.label(dialog, "RoughSummary"), "")
        self.assertEqual(self.label(dialog, "FinishSummary"), "")
        self.assertEqual([self.phase(dialog).itemText(k) for k in (1, 2)], ["平底粗相", "球头精相"])

    def assert_real_rows(self, dialog, page):
        review = self.review(dialog)
        self.assertEqual(review.offset, page["offset"])
        self.assertEqual(review.table.rowCount(), len(page["steps"]))
        self.assertEqual(review.table.columnCount(), 11)
        phase = next(entry for entry in page["phases"] if entry["phase"] == page["phase"])
        self.assertIn(phase["phase_hash"],
                      self.control(dialog, QLabel, page["phase"].title() + "Summary").toolTip())
        for index, step in enumerate(page["steps"]):
            row = [review.table.item(index, col).text() for col in range(11)]
            xyz = [", ".join(map(str, step[key])) for key in ("start_mm", "end_mm")]
            self.assertEqual(row[3:5], xyz)
            self.assertEqual(row[1], f"{phase['stage']['stage_id']} · {step['layer_index']+1} 层")
            self.assertIn(str(step["index"]+1), row[0])
            prior, drop = step["previous_nominal_z_mm"], step["nominal_engaged_drop_upper_mm"]
            self.assertEqual(row[5], ", ".join(map(str, prior)) if prior is not None else "—")
            if drop is not None:
                self.assertEqual(row[6], f"{drop} / {phase['stage']['max_stepdown_mm']}")
            else:
                self.assertIn("不计下切", row[6])
            if step["motion"] == "connect":
                self.assertIn("虚拟横移（非切削）", row[0])
            elif step["motion"] == "cut":
                self.assertIn("真实扫描切段", row[0])
            source = step["source_s19_action_index"]
            self.assertEqual(row[7], "—" if source is None else str(source+1))
            values = [step.get(k) for k in ("residual_upper_mm", "ball_tip_floor_mm", "nominal_ball_gap_upper_mm")]
            self.assertEqual(row[8:], ["—" if value is None else str(value) for value in values])
            if step["motion"] == "cut":
                self.assertEqual([cell != "—" for cell in row[8:]],
                                 [True, False, False] if page["phase"] == "rough" else [False, True, True])
            else:
                self.assertEqual(row[8:], ["—"] * 3)

    def test_actual_blank_menu_explicit_settings_and_frozen_per_phase_registry_parity_near_far(self):
        for anchor, mirror in (((0., 0.), False), (ball._FAR, True)):
            with self.subTest(anchor=anchor):
                grid, setup = ball.fixture(anchor, mirrored=mirror)
                self.install(grid)
                mark = self.c.create_line([1., 2.], [2., 4.], **self.c.guard())["entity_id"]
                self.c.select_entities([mark])
                spec = core.spec_pair(setup)
                before = self.state()
                dialog = self.open()
                dialog.resize(640, 412)
                self.application.processEvents()
                self.assertGreater(self.control(dialog, QScrollArea, "SetupScroll").verticalScrollBar().maximum(), 0)
                self.assertIsNone(self.control(dialog, QComboBox, "Grid").currentData())
                self.assertTrue(all(not entry.text() for entry in dialog.findChildren(QLineEdit)))
                self.assertEqual(self.input(dialog, "FinishToolId").accessibleName(), "球头刀 ID")
                self.assertEqual(self.input(dialog, "RoughToolId").accessibleName(), "平底刀 ID")
                self.assertFalse(self.control(dialog, QPushButton, "Save").isEnabled())
                self.assertFalse(any("输出" in b.text() for b in dialog.findChildren(QPushButton)))
                self.empty(dialog)
                self.prepare(dialog).click()
                self.assertIn("明确选择", dialog.findChild(QLabel, "error").text())
                self.fill(dialog, grid, spec)
                with (patch.object(self.c, "_relief_rough_ball_snapshot", wraps=self.c._relief_rough_ball_snapshot) as solve,
                      patch.object(self.c, "_relief_two_tool_snapshot", side_effect=AssertionError("not two flat tools"))):
                    QTest.mouseClick(self.prepare(dialog), Qt.MouseButton.LeftButton)
                    solve.assert_called_once_with(grid.id, spec, **self.c.guard())
                    self.assertEqual(dialog.findChild(QLabel, "error").text(), "")
                    self.assertEqual(self.tabs(dialog).currentIndex(), 1)
                    self.assertIsNone(self.phase(dialog).currentData())
                    self.assertIn(setup["frame"]["frame_id"], self.label(dialog, "Binding"))
                    self.assertIn("从原料顶", self.label(dialog, "FinishSummary"))
                    self.assertIn("名义球面间隙", self.label(dialog, "FinishSummary"))
                    for phase in ("rough", "finish"):
                        selector = self.phase(dialog)
                        index = ("rough", "finish").index(phase)
                        self.assertIn(spec["phases"][index]["setup"]["tool"]["tool_id"],
                                      self.label(dialog, phase.title()+"Summary"))
                        self.assertIn(spec["phases"][index]["setup"]["tool"]["tool_id"],
                                      selector.itemText(selector.findData(phase)))
                        self.assertIn(str(spec["phases"][index]["setup"]["safety_z_mm"]),
                                      self.label(dialog, phase.title()+"Summary"))

                    pages = []
                    for phase in ("rough", "finish", "rough"):
                        self.select_phase(dialog, phase)
                        review = self.review(dialog)
                        self.assertEqual(review.offset, 0)
                        self.assertEqual(review.snapshot.phase, phase)
                        group = review.snapshot.group
                        first = group.page(phase, 0, PAGE_SIZE)
                        self.assert_real_rows(dialog, first)
                        pages.append(first)
                        self.assertIsNotNone(first["next_offset"])
                        review.next.click()
                        second = group.page(phase, PAGE_SIZE, PAGE_SIZE)
                        self.assert_real_rows(dialog, second)
                        pages.append(second)
                        target = review.snapshot.operand.stage.layers[-1].first_step_index
                        review.layers.setCurrentIndex(review.layers.findData(target))
                        self.assertEqual(review.offset, target // PAGE_SIZE * PAGE_SIZE)
                        self.assertEqual(review.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), target)
                        self.assert_real_rows(dialog, group.page(phase, review.offset, PAGE_SIZE))
                    self.assertEqual(pages[:2], pages[-2:])
                    self.assertNotEqual(pages[0]["steps"][0]["start_mm"], pages[2]["steps"][0]["start_mm"])
                    solve.assert_called_once()
                for page in pages[:4]:
                    actual = self.tool(core._ENTRY, self.c.guard() | {"grid_id": grid.id, "spec": spec,
                        "phase": page["phase"], "limit": PAGE_SIZE, "plan_hash": page["plan_hash"],
                        "offset": page["offset"]})
                    self.assertEqual(page, actual)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.c.document.selection, (mark,))
                dialog.reject()

    def test_late_finish_invalid_wrong_phase_or_action_ref_late_hide_and_input_aba_clear_whole_group(self):
        grid, setup = ball.fixture(crest=True)
        self.install(grid)
        spec = core.spec_pair(setup)
        dialog = self.open()
        self.fill(dialog, grid, spec)
        before = self.state()
        finish = self.input(dialog, "FinishStepdown")
        finish.setText(".25")
        with (patch.object(self.c, "_relief_finishing_snapshot", wraps=self.c._relief_finishing_snapshot) as flat,
              patch.object(self.c, "_relief_finishing_ball_snapshot", wraps=self.c._relief_finishing_ball_snapshot) as sphere):
            self.prepare(dialog).click()
            flat.assert_called_once()
            sphere.assert_called_once()
        self.assertIn("球刀精相", dialog.findChild(QLabel, "error").text())
        self.assertIn("RELIEF_PROCESS_STEPDOWN", dialog.findChild(QLabel, "error").text())
        self.empty(dialog)
        finish.setText(str(spec["phases"][1]["stage"]["max_stepdown_mm"]))

        self.prepare(dialog).click()
        self.select_phase(dialog, "rough")
        first = RoughBallReview.page

        def alias(group, phase, offset, limit):
            return first(group, "finish" if phase == "rough" else "rough", offset, limit)

        with patch.object(RoughBallReview, "page", alias):
            self.review(dialog).next.click()
        self.empty(dialog)
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())

        self.prepare(dialog).click()
        self.select_phase(dialog, "finish")

        def wrong_source(group, phase, offset, limit):
            page = first(group, phase, offset, limit)
            page["steps"][-1]["source_s19_action_index"] = 4321
            return page

        with patch.object(RoughBallReview, "page", wrong_source):
            self.review(dialog).next.click()
        self.empty(dialog)
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())

        native = self.c._relief_rough_ball_snapshot

        def altered(*args, **kwargs):
            snapshot = native(*args, **kwargs)
            width = self.input(dialog, "RoughDiameter")
            keep = width.text()
            width.setText("2")
            width.setText(keep)
            return snapshot

        with patch.object(self.c, "_relief_rough_ball_snapshot", side_effect=altered):
            self.prepare(dialog).click()
        self.empty(dialog)
        self.prepare(dialog).click()
        self.select_phase(dialog, "finish")

        def late_hide(group, phase, offset, limit):
            page = first(group, phase, offset, limit)
            dialog.hide()
            dialog.show()
            return page

        with patch.object(RoughBallReview, "page", late_hide):
            self.review(dialog).next.click()
        self.empty(dialog)
        self.assertEqual(self.state(), before)

    def test_wrong_frozen_binding_and_real_project_change_retire_while_old_double_flat_route_remains(self):
        grid, setup = ball.fixture()
        other = replace(grid, id="other-grid")
        self.install(grid, other)
        spec = core.spec_pair(setup)
        dialog = self.open()
        self.fill(dialog, grid, spec)
        incorrect = self.c._relief_rough_ball_snapshot(other.id, spec, **self.c.guard())
        with patch.object(self.c, "_relief_rough_ball_snapshot", return_value=incorrect):
            self.prepare(dialog).click()
        self.empty(dialog)
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())
        self.prepare(dialog).click()
        self.select_phase(dialog, "rough")
        self.c.create_line([1., 2.], [2., 3.], **self.c.guard())
        self.c.undo(**self.c.guard())
        self.application.processEvents()
        self.empty(dialog)

        # Both coefficient declarations remain explicitly flat in the old entry.
        flat = core.spec_pair(setup | {"tool": setup["tool"] | {"kind": "flat_end"}})
        previous = self.action("浮雕双刀独立试算…")
        previous.trigger()
        self.application.processEvents()
        old_form = self.window._operation_form
        self.assertNotEqual(old_form.objectName(), _PREFIX + "Dialog")
        helper = self.helpers()
        helper.window, helper.c = self.window, self.c
        helper.fill(old_form, grid, flat)
        helper.prepare(old_form).click()
        helper.select_phase(old_form, "finish")
        legacy = helper.review(old_form)
        self.assertGreater(legacy.table.rowCount(), 0)
        self.assertEqual(legacy.table.columnCount(), 7)
        self.assertEqual(legacy.snapshot.source.parameters["tool"]["kind"], "flat_end")
        self.assertTrue(helper.control(old_form, QPushButton, "Save").isEnabled())


if __name__ == "__main__":
    unittest.main()
