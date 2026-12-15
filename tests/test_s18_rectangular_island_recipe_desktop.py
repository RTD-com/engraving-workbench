"""Actual desktop entry for a separately checked rectangular-island draft recipe."""

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as region_tests
import test_engraving_region_recipe as recipe_tests

_PREFIX = "rectangularIslandRecipe"
_VALUES = {
    "StockId": "desk-stock", "ToolId": "desk-tool", "FrameId": "desk-frame",
    "Left": "-3", "Bottom": "-4", "Right": "55", "Top": "51",
    "OriginX": "624793.25", "OriginY": "-431104.125",
    "Thickness": "6.25", "Diameter": "4", "Depth": "1.625", "Stepdown": ".75", "Stepover": "2",
    "SafeZ": "3.5",
}


class S18RectangularIslandRecipeDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = region_tests.EngravingRegionReviewDesktopTests.setUp
    open = region_tests.EngravingRegionReviewDesktopTests.open
    action = region_tests.EngravingRegionReviewDesktopTests.action
    polygon = region_tests.EngravingRegionReviewDesktopTests.polygon
    make_circle = region_tests.EngravingRegionReviewDesktopTests.make_circle
    fields = region_tests.EngravingRegionReviewDesktopTests.fields
    ready = region_tests.EngravingRegionReviewDesktopTests.ready
    check = region_tests.EngravingRegionReviewDesktopTests.check
    widget = staticmethod(region_tests.EngravingRegionReviewDesktopTests.widget)
    state = region_tests.EngravingRegionReviewDesktopTests.state

    @staticmethod
    def field(dialog, cls, name):
        return dialog.findChild(cls, _PREFIX + name)

    def click(self, dialog, name):
        QTest.mouseClick(self.field(dialog, QPushButton, name), Qt.MouseButton.LeftButton)

    def status(self, dialog):
        return self.field(dialog, QLabel, "Status").text()

    def make_pair(self, *, narrow=False):
        x, y = float(_VALUES["OriginX"]), float(_VALUES["OriginY"])
        outer = self.polygon([(x, y), (x+52, y), (x+52, y+48), (x, y+48)])
        shift = 3.99 if narrow else 12.
        inner = self.polygon([(x+shift, y+11), (x+30, y+11), (x+30, y+31), (x+shift, y+31)])
        return outer, inner

    def enter_recipe(self, outer, inner):
        region = self.open()
        entry = self.widget(region, QPushButton, "OpenRecipe")
        self.assertTrue(entry.isHidden())
        self.ready(region, outer, inner)
        self.check(region)
        self.assertTrue(entry.isVisible())
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), _PREFIX + "Dialog")
        return dialog

    def fill(self, dialog, **changes):
        for key, value in (_VALUES | changes).items():
            self.field(dialog, QLineEdit, key).setText(value)

    def recipe_and_context(self, outer, inner):
        x, y = float(_VALUES["OriginX"]), float(_VALUES["OriginY"])
        recipe = recipe_tests.EngravingRegionRecipeTests.recipe("rectangular_island_pocket", x, y, diameter=4)
        recipe.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        recipe["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-3, -4, 55, 51], "thickness_mm": 6.25}
        recipe["tool"]["tool_id"] = "desk-tool"
        recipe["frame"]["frame_id"] = "desk-frame"
        context, _ = recipe_tests.EngravingRegionRecipeTests.guard(self, outer, [inner])
        return recipe, context

    def overlay(self):
        # Verify the actual painter paths using their exposed Qt points, not just a counter.
        return tuple(tuple((path.elementAt(i).x, path.elementAt(i).y) for i in range(path.elementCount()))
                     for path in self.window.canvas._preview)

    def test_actual_menu_separate_checks_mcp_match_and_only_one_frozen_calculation(self):
        outer, inner = self.make_pair()
        self.c.select_entities([inner])
        before = self.state()
        transform = self.window.canvas.transform()
        dialog = self.enter_recipe(outer, inner)
        self.assertTrue(all(self.field(dialog, QLineEdit, key).text() == "" for key in _VALUES))
        self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertIn("未验证可加工", self.field(dialog, QLabel, "Scope").text())
        self.assertIn("方角避让会留余料", self.field(dialog, QLabel, "Scope").text())
        snapshot = self.c._engraving_region_toolpath_snapshot
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", wraps=snapshot) as called:
            self.click(dialog, "Inspect")
            self.assertIn("毛坯四边", self.status(dialog))
            self.assertIn("图纸工件原点", self.status(dialog))
            self.assertIn("离线试算值声明", self.status(dialog))
            self.field(dialog, QPushButton, "Preview").clicked.emit()
            called.assert_not_called()
            self.fill(dialog)
            self.click(dialog, "Inspect")
            self.assertIn("缺少：离线试算值声明", self.status(dialog))
            self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
            self.click(dialog, "Inspect")
            self.assertIn("尚未计算刀路", self.status(dialog))
            self.assertEqual(self.overlay(), ())
            called.assert_not_called()
            self.click(dialog, "Preview")
            called.assert_called_once()
            self.assertIn("3 层", self.status(dialog))
            layers = self.field(dialog, QComboBox, "Layer")
            self.assertEqual(layers.count(), 3)
            overlays = []
            for index in range(3):
                layers.setCurrentIndex(index)
                overlays.append(self.overlay())
            called.assert_called_once()
        recipe, context = self.recipe_and_context(outer, inner)
        prep = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)
        called.assert_called_once_with(recipe=recipe, recipe_hash=prep["recipe_hash"], **context)
        public = dict(recipe=recipe, recipe_hash=prep["recipe_hash"], **context)
        first = self.c.preview_engraving_region_toolpath(limit=100, **public)

        async def mcp_check():
            def dispatch(workspace, name, args):
                wire = json.dumps({"tool": name, "arguments": args}).encode()
                return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                answer = await make_server(self.folder).call_tool("preview_engraving_region_toolpath", public | {"limit": 100})
                self.assertEqual(answer.structured_content["result"], first)
        asyncio.run(mcp_check())

        from engraving.canvas import drawing_path
        from engraving.geometry import Line
        x, y = first["frame"]["origin_drawing_xy_mm"]
        paths = []
        offset, page = 0, first
        while True:
            paths.extend(page["steps"])
            offset = page["next_offset"]
            if offset is None:
                break
            page = self.c.preview_engraving_region_toolpath(limit=100, offset=offset, model_hash=first["model_hash"], **public)
        expected = {i: [] for i in range(3)}
        for row in paths:
            if row["motion"] == "cut":
                start, end = row["start_mm"], row["end_mm"]
                path = drawing_path(Line((start[0]+x, start[1]+y), (end[0]+x, end[1]+y)))
                expected[row["path_ref"][0]].append(tuple((path.elementAt(i).x, path.elementAt(i).y)
                                                         for i in range(path.elementCount())))
        self.assertEqual(overlays, list(map(tuple, expected.values())))
        self.assertEqual(self.window.canvas.transform(), transform)
        self.assertEqual(self.state(), before)

    def test_only_live_verified_rectangular_pair_and_failure_leaves_no_cut_overlay(self):
        outer, inner = self.make_pair(narrow=True)
        round_island = self.make_circle(624813, -431088, 2)
        before = self.state()
        region = self.open()
        entry = self.widget(region, QPushButton, "OpenRecipe")
        self.ready(region, outer, round_island)
        self.check(region)
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, region)
        self.ready(region, outer, inner)
        self.check(region)
        self.assertTrue(entry.isVisible())
        inner_field = self.fields(region)[1]
        inner_field.setEditText(round_island)
        inner_field.setEditText(inner)
        entry.clicked.emit()
        self.assertTrue(entry.isHidden())
        self.assertIs(self.window._operation_form, region)
        self.check(region)
        entry.click()
        dialog = self.window._operation_form
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.click(dialog, "Preview")
        self.assertIn("四侧均须留出正的补偿通道", self.status(dialog))
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), before)

    def test_input_aba_hide_context_and_late_preview_cannot_rearm_old_result(self):
        outer, inner = self.make_pair()
        before = self.state()
        dialog = self.enter_recipe(outer, inner)
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        diameter = self.field(dialog, QLineEdit, "Diameter")
        button = self.field(dialog, QPushButton, "Preview")
        real = self.c._engraving_region_toolpath_snapshot
        self.click(dialog, "Inspect")

        def aba_result(*args, **kwargs):
            result = real(*args, **kwargs)
            diameter.setText("5")
            diameter.setText("4")
            return result

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=aba_result):
            self.click(dialog, "Preview")
        self.assertEqual((self.overlay(), self.status(dialog)), ((), ""))
        self.assertFalse(button.isEnabled())
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        dialog.hide()
        dialog.show()
        self.assertEqual(self.overlay(), ())
        self.assertFalse(button.isEnabled())
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.assertEqual(self.state(), before)
        self.c.select_entities([outer])
        self.c.select_entities([inner])
        self.assertFalse(button.isEnabled())
        self.assertEqual(self.overlay(), ())
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
