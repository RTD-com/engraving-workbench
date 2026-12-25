"""Desktop S22 nominal points through the real dual-island region menu."""

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QPlainTextEdit, QPushButton, QTableWidget, QTabWidget

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as two

_TOOL = "inspect_engraving_region_preview_points"
_PREFIX = "rectangularIslandProbe"


class S22EngravingRegionPreviewPointsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = two.S18TwoRectangularIslandsDesktopTests.setUp
    open = two.S18TwoRectangularIslandsDesktopTests.open
    action = two.S18TwoRectangularIslandsDesktopTests.action
    fields = two.S18TwoRectangularIslandsDesktopTests.fields
    field = staticmethod(two.S18TwoRectangularIslandsDesktopTests.field)
    selectors = two.S18TwoRectangularIslandsDesktopTests.selectors
    check = two.S18TwoRectangularIslandsDesktopTests.check
    add_island = two.S18TwoRectangularIslandsDesktopTests.add_island
    widget = staticmethod(two.S18TwoRectangularIslandsDesktopTests.widget)
    polygon = two.S18TwoRectangularIslandsDesktopTests.polygon
    make_circle = two.S18TwoRectangularIslandsDesktopTests.make_circle
    scene = two.S18TwoRectangularIslandsDesktopTests.scene
    enter = two.S18TwoRectangularIslandsDesktopTests.enter
    fill = two.S18TwoRectangularIslandsDesktopTests.fill
    click = two.S18TwoRectangularIslandsDesktopTests.click
    overlay = two.S18TwoRectangularIslandsDesktopTests.overlay
    state = two.S18TwoRectangularIslandsDesktopTests.state
    enter_recipe = single.S18RectangularIslandRecipeDesktopTests.enter_recipe
    ready = single.S18RectangularIslandRecipeDesktopTests.ready

    def prepare(self, rim, ids):
        region, _, entry = self.selectors(rim, ids)
        dialog = self.enter(region, entry)
        self.dialog = dialog
        for suffix, kind in (("Tabs", QTabWidget), ("Toggle", QPushButton), ("Inspect", QPushButton), ("Input", QPlainTextEdit),
                             ("Table", QTableWidget), ("Frame", QComboBox), ("Status", QLabel), ("Source", QLabel)):
            widget = dialog.findChild(kind, _PREFIX + suffix)
            self.assertIsNotNone(widget, suffix)
            setattr(self, "w_" + suffix, widget)
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertFalse(self.w_Toggle.isEnabled())  # A validated recipe without a visible path is insufficient.
        self.assertFalse(self.w_Input.isVisible())
        self.assertEqual(self.w_Input.toPlainText(), "")
        return dialog

    def registered(self, payload):
        def dispatch(workspace, name, args):
            raw = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), raw)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as connection:
                answer = await make_server(self.folder).call_tool(_TOOL, payload)
                connection.assert_called_once()
                return answer.structured_content["result"]

        return asyncio.run(call())

    def rows(self):
        return [self.w_Table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(self.w_Table.rowCount())]

    def test_actual_menu_scoped_explicit_points_and_all_frames_match_registered_mcp(self):
        rim, left, right, untouched = self.scene()
        self.c.select_entities([untouched])
        before = self.state()
        dialog = self.prepare(rim, [right, left])
        with patch.object(self.c, _TOOL, wraps=getattr(self.c, _TOOL)) as compute:
            self.w_Inspect.clicked.emit()
            compute.assert_not_called()
            self.click(dialog, "Preview")
            overlay = self.overlay()
            self.assertTrue(overlay)
            self.assertTrue(self.w_Toggle.isEnabled())
            self.assertFalse(self.w_Input.isVisible())
            QTest.mouseClick(self.w_Toggle, Qt.MouseButton.LeftButton)
            self.assertTrue(self.w_Input.isVisible())
            self.assertFalse(self.w_Inspect.isEnabled())
            self.assertEqual(self.w_Input.toPlainText(), "")
            self.assertIn("624793.25, -431104.125", self.w_Source.text())
            self.assertIn("工件", self.w_Input.accessibleName())
            self.w_Input.setPlainText("14, 22\n37，22\n26, 22\n-3, -4")
            QTest.keyClick(self.w_Input, Qt.Key.Key_Return)
            compute.assert_not_called()
            self.assertIs(self.window._operation_form, dialog)
            QTest.mouseClick(self.w_Inspect, Qt.MouseButton.LeftButton)
            compute.assert_called_once()
            request = compute.call_args.kwargs
            self.assertEqual(request["points_work_xy_mm"], [[14., 22.], [37., 22.], [26., 22.], [-3., -4.]])
            self.assertEqual(request["island_ids"], [right, left])
            self.assertIn(request["model_hash"], self.w_Source.text())
            expected = self.registered(request)
            # Only the explicit click and the independent registered MCP request ran the kernel.
            self.assertEqual(compute.call_count, 2)
            self.assertEqual(self.w_Frame.currentIndex(), expected["frame_count"] - 1)
            self.assertEqual(self.rows(), expected["frames"][-1]["samples"])
            self.assertEqual([r["status"] for r in self.rows()], ["unreached", "unreached", "lowered", "unreached"])
            self.assertEqual(self.w_Table.item(2, 3).text(), "名义高度降低")
            self.assertEqual(self.w_Table.item(0, 6).text(), "—")
            self.assertEqual(self.w_Table.item(2, 6).text(), str(expected["frames"][-1]["samples"][2]["last_lowering_action_index"]))
            for idx, frame in enumerate(expected["frames"]):
                self.w_Frame.setCurrentIndex(idx)
                self.assertEqual(self.rows(), frame["samples"])
                self.assertIn("从 0 起", self.w_Status.text())
            self.w_Frame.setCurrentIndex(0)
            self.assertIn("原料顶", self.w_Status.text())
            self.assertEqual(compute.call_count, 2)
            self.assertEqual(self.overlay(), overlay)
        self.assertEqual(self.state(), before)

    def test_single_recipe_has_no_point_panel_and_failed_dual_trial_never_enables_it(self):
        rim, left, right, _ = self.scene(narrow=True)
        before = self.state()
        one = self.enter_recipe(rim, left)
        self.assertIsNone(one.findChild(QPushButton, _PREFIX + "Toggle"))
        self.fill(one)
        self.field(one, QCheckBox, "TrialSource").setChecked(True)
        self.click(one, "Inspect")
        self.click(one, "Preview")
        self.assertTrue(self.overlay())
        self.click(one, "Close")

        dialog = self.prepare(rim, [left, right])
        self.click(dialog, "Preview")
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.w_Toggle.isEnabled())
        with patch.object(self.c, _TOOL) as compute:
            self.w_Toggle.clicked.emit()
            self.w_Inspect.clicked.emit()
            compute.assert_not_called()
        self.assertEqual(self.state(), before)

    def test_bad_points_and_aba_collapse_retrial_and_close_cannot_restore_earlier_rows(self):
        rim, left, right, _ = self.scene()
        before = self.state()
        dialog = self.prepare(rim, [left, right])
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        probe = getattr(self.c, _TOOL)
        with patch.object(self.c, _TOOL, wraps=probe) as compute:
            for wrong, reason in (("2,1e-999", "可表示"), ("3", "X, Y"), ("9,10\n"*65, "64")):
                self.w_Input.setPlainText(wrong)
                self.w_Inspect.click()
                self.assertIn(reason, self.w_Status.text())
                self.assertEqual(self.rows(), [])
            compute.assert_not_called()
            self.w_Input.setPlainText("29,22")
            self.w_Inspect.click()
            self.assertTrue(self.rows())
            self.w_Input.setPlainText("9000,22")
            self.assertEqual(self.rows(), [])
            self.w_Inspect.click()
            self.assertIn("不在声明的毛坯边界内", self.w_Status.text())
            self.assertEqual(self.rows(), [])
            self.assertEqual(compute.call_count, 2)

        self.w_Input.setPlainText("29,22")

        def late(**kwargs):
            result = probe(**kwargs)
            self.w_Input.setPlainText("28,22")
            self.w_Input.setPlainText("29,22")
            return result

        with patch.object(self.c, _TOOL, side_effect=late):
            self.w_Inspect.click()
        self.assertEqual(self.rows(), [])
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        self.w_Tabs.setCurrentIndex(0)
        self.assertFalse(self.w_Input.isVisible())
        self.assertEqual(self.rows(), [])
        self.w_Toggle.click()
        self.assertEqual(self.rows(), [])
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        self.w_Tabs.setCurrentIndex(0)
        self.click(dialog, "Preview")
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.w_Toggle.click()
        self.w_Input.setPlainText("29,22")

        def closed(**kwargs):
            reply = probe(**kwargs)
            self.click(dialog, "Close")
            return reply

        with patch.object(self.c, _TOOL, side_effect=closed):
            self.w_Inspect.click()
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), before)

    def test_preview_ownership_minimize_and_actual_revision_invalidate_points(self):
        rim, left, right, _ = self.scene()
        before = self.state()
        dialog = self.prepare(rim, [right, left])
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText("29,22")
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        dialog.showMinimized()
        dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state(), before)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText("29,22")
        self.w_Inspect.click()
        self.assertTrue(self.rows())

        def late(**kwargs):
            reply = original(**kwargs)
            self.c.move_entities([left], [0, .125], **self.c.guard())
            return reply

        original = getattr(self.c, _TOOL)
        with patch.object(self.c, _TOOL, side_effect=late) as compute:
            self.w_Inspect.click()
            self.w_Inspect.clicked.emit()
            compute.assert_called_once()
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])  # Only the explicit external edit can change the drawing.
