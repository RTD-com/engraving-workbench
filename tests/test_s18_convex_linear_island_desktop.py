"""Actual desktop convex-island workflow shares the exact declared recipe with MCP."""

from collections import defaultdict
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QTabWidget

import test_engraving_region_recipe as recipes
import test_engraving_region_review_desktop as region
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as double

_MODE = "convex_linear_island_pocket"
_TRIANGLE = ((13, 9.625), (41, 16.25), (23, 36.125))
_PENTAGON = ((12.125, 16), (25.625, 10), (39.25, 17.5), (29, 35.125), (18.25, 31))
_NEAR = (-4.125, 3.5)
_FAR = (717_481.625, -637_416.75)


class S18ConvexLinearIslandDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = region.EngravingRegionReviewDesktopTests.setUp
    open = region.EngravingRegionReviewDesktopTests.open
    action = region.EngravingRegionReviewDesktopTests.action
    polygon = region.EngravingRegionReviewDesktopTests.polygon
    make_circle = region.EngravingRegionReviewDesktopTests.make_circle
    fields = region.EngravingRegionReviewDesktopTests.fields
    ready = region.EngravingRegionReviewDesktopTests.ready
    check = region.EngravingRegionReviewDesktopTests.check
    add_island = region.EngravingRegionReviewDesktopTests.add_island
    widget = staticmethod(region.EngravingRegionReviewDesktopTests.widget)
    state = region.EngravingRegionReviewDesktopTests.state
    field = staticmethod(single.S18RectangularIslandRecipeDesktopTests.field)
    click = single.S18RectangularIslandRecipeDesktopTests.click
    status = single.S18RectangularIslandRecipeDesktopTests.status
    fill = single.S18RectangularIslandRecipeDesktopTests.fill
    overlay = single.S18RectangularIslandRecipeDesktopTests.overlay
    mcp_steps = double.S18TwoRectangularIslandsDesktopTests.mcp_steps

    def scene(self, origin, points, *, mirror=False):
        ox, oy = origin
        work = tuple((52-x if mirror else x, y) for x, y in points)
        outer = self.polygon([(ox, oy), (ox+52, oy), (ox+52, oy+48), (ox, oy+48)])
        island = self.polygon([(ox+x, oy+y) for x, y in work])
        return outer, island, work

    def enter(self, outer, island):
        dialog = self.open()
        entry = self.widget(dialog, QPushButton, "OpenRecipe")
        self.assertTrue(entry.isHidden())
        self.assertEqual(tuple(box.currentText() for box in self.fields(dialog)), ("", ""))
        self.ready(dialog, outer, island)
        self.assertTrue(entry.isHidden())
        self.check(dialog)
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), "凸直边岛离线配方…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "rectangularIslandRecipeDialog")
        self.assertEqual(dialog.windowTitle(), "凸直边岛离线配方（只读）")
        return dialog

    def recipe(self, outer, island, origin):
        recipe = recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=4)
        recipe.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        recipe["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-3, -4, 55, 51], "thickness_mm": 6.25}
        recipe["tool"]["tool_id"] = "desk-tool"
        recipe["frame"]["frame_id"] = "desk-frame"
        context, region_report = recipes.EngravingRegionRecipeTests.guard(self, outer, [island])
        self.assertEqual((region_report["status"], region_report["s18_candidate_mode"]), ("verified", _MODE))
        return recipe, context

    def fill_and_check(self, dialog, origin):
        self.fill(dialog, OriginX=str(origin[0]), OriginY=str(origin[1]))
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertIn("尚未计算刀路", self.status(dialog))

    def test_actual_action_layers_match_live_mcp_without_proxy_or_defaults(self):
        for origin, shape, mirror in ((_NEAR, _TRIANGLE, False), (_FAR, _PENTAGON, True)):
            with self.subTest(origin=origin, mirror=mirror):
                outer, island, polygon = self.scene(origin, shape, mirror=mirror)
                outside_selection = self.make_circle(origin[0]+5, origin[1]+6, 1)
                self.c.select_entities([outside_selection])
                before = self.state()
                view = self.window.canvas.transform()
                dialog = self.enter(outer, island)
                self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                                 [f'外框 ID "{outer}"', f'保留岛 ID "{island}"'])
                self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
                self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
                self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
                self.assertIsNone(dialog.findChild(QTabWidget, "rectangularIslandProbeTabs"))
                self.assertIsNone(dialog.findChild(QPushButton, "rectangularIslandProbeToggle"))
                scope = self.field(dialog, QLabel, "Scope").text()
                for phrase in ("原斜边", "方形外扩", "可能留余料", "不保证完整覆盖", "未验证可加工"):
                    self.assertIn(phrase, scope)

                live = self.c._engraving_region_toolpath_snapshot
                returned = []

                def compute(**args):
                    self.assertFalse(self.field(dialog, QPushButton, "Inspect").isEnabled())
                    self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
                    self.field(dialog, QPushButton, "Preview").clicked.emit()
                    pair = live(**args)
                    returned.append(pair[1])
                    return pair

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=compute) as called:
                    self.click(dialog, "Inspect")
                    self.assertIn("图纸工件原点", self.status(dialog))
                    self.assertIn("离线试算值声明", self.status(dialog))
                    self.field(dialog, QPushButton, "Preview").clicked.emit()
                    self.fill_and_check(dialog, origin)
                    called.assert_not_called()
                    self.assertEqual(self.overlay(), ())
                    self.click(dialog, "Preview")
                    self.assertIn("3 层", self.status(dialog))
                    self.assertIn("不显示虚拟连接", self.status(dialog))
                    layer = self.field(dialog, QComboBox, "Layer")
                    layers = []
                    for index, depth in enumerate((-.75, -1.5, -1.625)):
                        self.assertIn(f"Z {depth:g} mm", layer.itemText(index))
                        layer.setCurrentIndex(index)
                        layers.append(self.overlay())
                    self.assertEqual(layer.count(), 3)
                    called.assert_called_once()
                recipe, context = self.recipe(outer, island, origin)
                recipe_hash = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)["recipe_hash"]
                public = dict(recipe=recipe, recipe_hash=recipe_hash, **context)
                called.assert_called_once_with(**public)
                summary, actions = self.mcp_steps(public)
                self.assertEqual(returned[0]["model_hash"], summary["model_hash"])
                self.assertEqual(summary["source"]["entity_ids"], [outer, island])
                self.assertEqual(summary["keepout_buffer"], "convex_polygon_minkowski_square")
                self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
                self.assertTrue(summary["residual_material_possible"])
                expected = defaultdict(list)
                xmin, ymin = map(min, zip(*polygon))
                xmax, ymax = map(max, zip(*polygon))
                entered_box = False
                for action in actions:
                    if action["motion"] != "cut":
                        continue
                    a, b = action["start_mm"], action["end_mm"]
                    x1, x2 = sorted((a[0], b[0]))
                    entered_box |= ymin < a[1] < ymax and max(x1, xmin) < min(x2, xmax)
                    expected[action["path_ref"][0]].append(((a[0]+origin[0], -(a[1]+origin[1])),
                                                             (b[0]+origin[0], -(b[1]+origin[1]))))
                self.assertTrue(entered_box, "display comes from true computed oblique clearance, not a bounding box")
                self.assertEqual(layers, [tuple(lines) for lines in expected.values()])
                self.assertEqual(self.state(), before)
                self.assertEqual(self.window.canvas.transform(), view)
                self.click(dialog, "Close")

    def test_only_current_supported_single_shape_launches_and_narrow_trial_refuses_all(self):
        outer, island, _ = self.scene(_NEAR, ((3.75, 16), *_PENTAGON[1:]))
        cx, cy = _NEAR
        concave = self.polygon([(cx+x, cy+y) for x, y in ((10, 10), (34, 10), (21, 19), (36, 30), (12, 29))])
        circle = self.make_circle(cx+44, cy+36, 2.)
        before = self.state()
        dialog = self.open()
        entry = self.widget(dialog, QPushButton, "OpenRecipe")
        for shape in (concave, circle):
            self.ready(dialog, outer, shape)
            self.check(dialog)
            self.assertTrue(entry.isHidden())
            entry.clicked.emit()
            self.assertIs(self.window._operation_form, dialog)
        self.ready(dialog, outer, island)
        self.check(dialog)
        self.assertTrue(entry.isVisible())
        _, inner = self.fields(dialog)
        inner.setEditText(concave)
        inner.setEditText(island)
        self.assertTrue(entry.isHidden())
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, dialog)
        extra = self.add_island(dialog, 2)
        extra.setEditText(circle)
        self.check(dialog)
        self.assertTrue(entry.isHidden())
        dialog = self.enter(outer, island)
        self.fill_and_check(dialog, _NEAR)
        self.click(dialog, "Preview")
        self.assertIn("未生成刀路", self.status(dialog))
        self.assertIn("扫描通道", self.status(dialog))
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.field(dialog, QComboBox, "Layer").count(), 0)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), before)

    def test_formula_edit_or_selection_aba_late_close_and_document_change_clear(self):
        outer, island, _ = self.scene(_FAR, _TRIANGLE)
        before = self.state()
        dialog = self.enter(outer, island)
        self.fill_and_check(dialog, _FAR)
        live = self.c._engraving_region_toolpath_snapshot
        x = self.field(dialog, QLineEdit, "OriginX")

        def late_edit(**args):
            pair = live(**args)
            original = x.text()
            x.setText("3.125")
            x.setText(original)
            return pair

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=late_edit):
            self.click(dialog, "Preview")
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        dialog.showMinimized()
        dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.click(dialog, "Inspect")

        def late_close(**args):
            pair = live(**args)
            self.click(dialog, "Close")
            return pair

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=late_close):
            self.click(dialog, "Preview")
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state(), before)
        dialog = self.enter(outer, island)
        self.fill_and_check(dialog, _FAR)
        self.click(dialog, "Preview")
        selection = list(self.c.document.selection)
        epoch = self.c.document.selection_epoch
        self.c.select_entities([outer] if selection != [outer] else [island])
        self.c.select_entities(selection)
        self.app.processEvents()
        self.assertEqual(self.c.document.selection_epoch, epoch+2)
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.overlay(), ())
        dialog = self.enter(outer, island)
        self.fill_and_check(dialog, _FAR)
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([island], (0, .125), **self.c.guard())
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])
