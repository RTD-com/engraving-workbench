"""Share the exact two-island recipe with the live region workflow."""

import asyncio
from collections import defaultdict
from fractions import Fraction
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as region
import test_engraving_region_recipe as recipes
import test_s18_rectangular_island_recipe_desktop as single


_MODE = "two_rectangular_islands_pocket"
_LEFT = (8.125, 9.25, 21.25, 30.5)
_RIGHT = (32.5, 17.625, 43.75, 38.875)


class S18TwoRectangularIslandsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = region.EngravingRegionReviewDesktopTests.setUp
    open = region.EngravingRegionReviewDesktopTests.open
    action = region.EngravingRegionReviewDesktopTests.action
    polygon = region.EngravingRegionReviewDesktopTests.polygon
    make_circle = region.EngravingRegionReviewDesktopTests.make_circle
    fields = region.EngravingRegionReviewDesktopTests.fields
    check = region.EngravingRegionReviewDesktopTests.check
    add_island = region.EngravingRegionReviewDesktopTests.add_island
    widget = staticmethod(region.EngravingRegionReviewDesktopTests.widget)
    state = region.EngravingRegionReviewDesktopTests.state
    field = staticmethod(single.S18RectangularIslandRecipeDesktopTests.field)
    click = single.S18RectangularIslandRecipeDesktopTests.click
    status = single.S18RectangularIslandRecipeDesktopTests.status
    fill = single.S18RectangularIslandRecipeDesktopTests.fill
    overlay = single.S18RectangularIslandRecipeDesktopTests.overlay

    def scene(self, *, narrow=False):
        ox, oy = map(float, (single._VALUES["OriginX"], single._VALUES["OriginY"]))

        def rectangle(box, flip=False):
            a, b, c, d = box
            points = [(ox+a, oy+b), (ox+c, oy+b), (ox+c, oy+d), (ox+a, oy+d)]
            return self.polygon(points[::-1] if flip else points)

        rim = rectangle((0, 0, 52, 48))
        left = rectangle(_LEFT, True)
        right = rectangle((25.25, *_RIGHT[1:]) if narrow else _RIGHT)
        circle = self.make_circle(ox+39, oy+41, 1)
        return rim, left, right, circle

    def selectors(self, rim, ids):
        dialog = self.open()
        outer, first = self.fields(dialog)
        self.assertEqual((outer.currentText(), first.currentText()), ("", ""))
        outer.setCurrentIndex(outer.findData(rim))
        first.setEditText(ids[0])
        second = self.add_island(dialog, 2)
        entry = self.widget(dialog, QPushButton, "OpenRecipe")
        self.assertTrue(entry.isHidden())
        self.assertFalse(self.widget(dialog, QPushButton, "Check").isEnabled())
        second.setEditText(ids[1])
        return dialog, second, entry

    def enter(self, region_dialog, entry):
        self.check(region_dialog)
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), "双矩形岛离线配方…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), "双矩形岛离线配方（只读）")
        return dialog

    def declared(self, rim, ids):
        recipe = recipes.EngravingRegionRecipeTests.recipe(_MODE, 624793.25, -431104.125, diameter=4)
        recipe.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        recipe["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-3, -4, 55, 51], "thickness_mm": 6.25}
        recipe["tool"]["tool_id"] = "desk-tool"
        recipe["frame"]["frame_id"] = "desk-frame"
        context, _ = recipes.EngravingRegionRecipeTests.guard(self, rim, ids)
        return recipe, context

    def mcp_steps(self, public):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)

        async def read():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.folder)
                async def page(**args):
                    answer = await server.call_tool("preview_engraving_region_toolpath", public | args)
                    return answer.structured_content["result"]

                first = await page(limit=100)
                steps = list(first["steps"])
                part = first
                while part["next_offset"] is not None:
                    part = await page(limit=100, offset=part["next_offset"], model_hash=first["model_hash"])
                    steps.extend(part["steps"])
                return first, steps

        return asyncio.run(read())

    def test_explicit_double_recipe_renders_exact_separate_mcp_segments_on_each_layer(self):
        rim, left, right, circle = self.scene()
        self.c.select_entities([circle, left])
        state = self.state()
        transform = self.window.canvas.transform()
        ids = [right, left]  # User order differs from drawing order and horizontal order.
        review, _, entry = self.selectors(rim, ids)
        self.assertEqual(self.overlay(), ())
        dialog = self.enter(review, entry)
        self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                         [f'外框 ID "{rim}"', f'保留岛 1 ID "{right}"', f'保留岛 2 ID "{left}"'])
        self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
        self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
        self.assertIn("方角避让会留余料", self.field(dialog, QLabel, "Scope").text())
        self.assertIn("未验证可加工", self.field(dialog, QLabel, "Scope").text())

        snapshot = self.c._engraving_region_toolpath_snapshot
        def compute(**kwargs):
            self.assertFalse(self.field(dialog, QPushButton, "Inspect").isEnabled())
            self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
            self.field(dialog, QPushButton, "Preview").clicked.emit()
            return snapshot(**kwargs)

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=compute) as called:
            self.click(dialog, "Inspect")
            self.assertIn("图纸工件原点", self.status(dialog))
            self.fill(dialog, OriginX="1e-999")
            self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
            self.click(dialog, "Inspect")
            self.assertIn("可表示", self.status(dialog))
            self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
            self.fill(dialog)
            self.click(dialog, "Inspect")
            self.assertIn("尚未计算刀路", self.status(dialog))
            called.assert_not_called()
            self.click(dialog, "Preview")
            self.assertIn("3 层", self.status(dialog))
            layer = self.field(dialog, QComboBox, "Layer")
            screens = []
            for index in range(layer.count()):
                layer.setCurrentIndex(index)
                screens.append(self.overlay())
            called.assert_called_once()
        recipe, context = self.declared(rim, ids)
        prep = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)
        public = dict(recipe=recipe, recipe_hash=prep["recipe_hash"], **context)
        called.assert_called_once_with(**public)
        summary, rows = self.mcp_steps(public)
        self.assertFalse(summary["machine_ready"])
        self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
        self.assertEqual(summary["source"]["entity_ids"], [rim, *ids])
        xs, ys = summary["frame"]["origin_drawing_xy_mm"]
        expected = defaultdict(list)
        scans = defaultdict(lambda: defaultdict(list))
        for row in rows:
            a, b = row["start_mm"], row["end_mm"]
            if row["motion"] == "connect":
                self.assertEqual((a[2], b[2]), (3.5, 3.5))
            if row["motion"] == "cut":
                stage = row["path_ref"][0]
                expected[stage].append(((a[0]+xs, -(a[1]+ys)), (b[0]+xs, -(b[1]+ys))))
                scans[stage][a[1]].append(tuple(sorted(map(Fraction, (a[0], b[0])))))
        self.assertEqual(screens, [tuple(lines) for lines in expected.values()])
        self.assertEqual(len(screens), 3)
        for layer_rows in scans.values():
            overlap = [sorted(segments) for y, segments in layer_rows.items() if _RIGHT[1] <= y <= _LEFT[3]]
            self.assertTrue(overlap)
            for pieces in overlap:
                self.assertEqual(len(pieces), 3)
                a, b, c = pieces
                self.assertLess(a[1], Fraction(_LEFT[0])-2)
                self.assertGreater(b[0], Fraction(_LEFT[2])+2)
                self.assertLess(b[1], Fraction(_RIGHT[0])-2)
                self.assertGreater(c[0], Fraction(_RIGHT[2])+2)
        self.assertEqual(self.window.canvas.transform(), transform)
        self.assertEqual(self.state(), state)

    def test_only_current_double_topology_can_launch_and_failed_clearance_draws_nothing(self):
        rim, left, right, circle = self.scene(narrow=True)
        state = self.state()
        review, second, entry = self.selectors(rim, [left, circle])
        self.check(review)
        self.assertTrue(entry.isHidden())
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, review)
        second.setEditText(right)
        self.check(review)
        self.assertTrue(entry.isVisible())
        second.setEditText(circle)
        second.setEditText(right)
        self.assertTrue(entry.isHidden())
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, review)
        dialog = self.enter(review, entry)
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertIn("必须严格分离", self.status(dialog))
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.field(dialog, QComboBox, "Layer").count(), 0)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), state)

    def test_double_recipe_discards_late_results_across_edits_close_and_project_changes(self):
        rim, left, right, _ = self.scene()
        state = self.state()
        review, _, entry = self.selectors(rim, [left, right])
        dialog = self.enter(review, entry)
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        origin = self.field(dialog, QLineEdit, "OriginX")
        snapshot = self.c._engraving_region_toolpath_snapshot

        def after_aba(**kwargs):
            result = snapshot(**kwargs)
            origin.setText("624792.25")
            origin.setText(single._VALUES["OriginX"])
            return result

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=after_aba):
            self.click(dialog, "Preview")
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual((self.status(dialog), self.overlay()), ("", ()))
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        dialog.showMinimized()
        dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.click(dialog, "Inspect")

        def after_close(**kwargs):
            result = snapshot(**kwargs)
            self.click(dialog, "Close")
            return result

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=after_close):
            self.click(dialog, "Preview")
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), state)
        review, _, entry = self.selectors(rim, [left, right])
        dialog = self.enter(review, entry)
        self.fill(dialog)
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([right], [0, .125], **self.c.guard())
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.state()[-1], state[-1])
