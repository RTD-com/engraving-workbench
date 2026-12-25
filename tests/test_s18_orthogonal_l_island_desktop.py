"""The desktop L-island trial must paint the verified cut-only MCP result."""

from collections import defaultdict
from fractions import Fraction
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QTabWidget

import test_engraving_region_recipe as recipes
import test_engraving_region_review_desktop as region
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as double

_MODE = "orthogonal_l_island_pocket"
_NEAR = (-3.375, 5.125)
_FAR = (-589_640.875, 647_721.25)
_L_ONE = ((10.75, 8), (38, 8), (38, 22.25), (25.875, 22.25), (25.875, 39), (10.75, 39))
_L_TWO = ((11.375, 10), (41, 10), (41, 19.75), (24.625, 19.75), (24.625, 36.25), (11.375, 36.25))


class S18OrthogonalLIslandDesktopTests(unittest.TestCase):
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

    def scene(self, origin, contour, *, reflected=False):
        ox, oy = origin

        def move(x, y):
            return (52-x, 48-y) if reflected else (x, y)

        rim = self.polygon([(ox, oy), (ox+52, oy), (ox+52, oy+48), (ox, oy+48)])
        points = [move(*p) for p in contour]
        island = self.polygon([(ox+x, oy+y) for x, y in (points[::-1] if reflected else points)])
        x, y = zip(points[2], points[3], points[4])
        return rim, island, (min(x), min(y), max(x), max(y))

    def enter(self, rim, island):
        review = self.open()
        entry = self.widget(review, QPushButton, "OpenRecipe")
        self.assertEqual(tuple(box.currentText() for box in self.fields(review)), ("", ""))
        self.assertTrue(entry.isHidden())
        self.ready(review, rim, island)
        self.assertTrue(entry.isHidden())
        self.check(review)
        self.assertIn("正交 L 岛", self.widget(review, QLabel, "Candidate").text())
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), "正交 L 岛离线配方…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "rectangularIslandRecipeDialog")
        self.assertEqual(dialog.windowTitle(), "正交 L 岛离线配方（只读）")
        return dialog

    def prepare(self, dialog, origin):
        self.fill(dialog, OriginX=str(origin[0]), OriginY=str(origin[1]))
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertIn("尚未计算刀路", self.status(dialog))
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled())

    def public_request(self, rim, island, origin):
        recipe = recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=4)
        recipe.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        recipe["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-3, -4, 55, 51], "thickness_mm": 6.25}
        recipe["tool"]["tool_id"] = "desk-tool"
        recipe["frame"]["frame_id"] = "desk-frame"
        context, verified = recipes.EngravingRegionRecipeTests.guard(self, rim, [island])
        self.assertEqual((verified["status"], verified["s18_candidate_mode"]), ("verified", _MODE))
        recipe_hash = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)["recipe_hash"]
        return dict(recipe=recipe, recipe_hash=recipe_hash, **context)

    def assume_empty(self, dialog):
        self.assertEqual(self.overlay(), ())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        layers = self.field(dialog, QComboBox, "Layer")
        self.assertFalse(layers.isEnabled())
        self.assertEqual(layers.count(), 0)

    def test_actual_action_frozen_layers_use_real_mcp_cut_only_and_enter_original_recess(self):
        for origin, shape, reflected in ((_NEAR, _L_ONE, False), (_FAR, _L_TWO, True)):
            with self.subTest(origin=origin, reflected=reflected):
                outer, island, notch = self.scene(origin, shape, reflected=reflected)
                other = self.make_circle(origin[0]+5, origin[1]+6, 1)
                self.c.select_entities([other])
                before, view = self.state(), self.window.canvas.transform()
                dialog = self.enter(outer, island)
                self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                                 [f'外框 ID "{outer}"', f'保留岛 ID "{island}"'])
                self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
                self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
                self.assertIsNone(dialog.findChild(QTabWidget, "rectangularIslandProbeTabs"))
                scope = self.field(dialog, QLabel, "Scope").text()
                for text in ("外框按刀具内缩", "两条原臂", "可能留余料", "不保证完整覆盖", "未验证可加工"):
                    self.assertIn(text, scope)
                self.assume_empty(dialog)
                frozen = []
                real = self.c._engraving_region_toolpath_snapshot

                def calculate(**kwargs):
                    self.field(dialog, QPushButton, "Preview").clicked.emit()
                    outcome = real(**kwargs)
                    frozen.append(outcome[1])
                    return outcome

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=calculate) as called:
                    self.click(dialog, "Inspect")
                    self.assertIn("图纸工件原点", self.status(dialog))
                    self.assertIn("离线试算值声明", self.status(dialog))
                    self.prepare(dialog, origin)
                    self.assertNotIn("有切线进入原凹角", self.status(dialog))
                    self.assertEqual(self.overlay(), ())
                    called.assert_not_called()
                    self.click(dialog, "Preview")
                    self.assertIn("有切线进入原凹角，不代表完整覆盖", self.status(dialog))
                    self.assertIn("不显示虚拟连接", self.status(dialog))
                    combo = self.field(dialog, QComboBox, "Layer")
                    layers = []
                    for index, depth in enumerate((-.75, -1.5, -1.625)):
                        self.assertIn(f"Z {depth:g} mm", combo.itemText(index))
                        combo.setCurrentIndex(index)
                        layers.append(self.overlay())
                public = self.public_request(outer, island, origin)
                called.assert_called_once_with(**public)
                summary, steps = self.mcp_steps(public)
                self.assertEqual(frozen[0]["model_hash"], summary["model_hash"])
                self.assertTrue(summary["concavity_scan_verified"])
                self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
                self.assertTrue(any(m["motion"] == "connect" for m in steps))
                a, b, c, d = map(Fraction, notch)
                drawn, entered = defaultdict(list), set()
                for step in steps:
                    if step["motion"] != "cut":
                        continue
                    x1, y1, z = step["start_mm"]
                    x2, y2, _ = step["end_mm"]
                    frame = step["path_ref"][0]
                    drawn[frame].append(((x1+origin[0], -(y1+origin[1])),
                                         (x2+origin[0], -(y2+origin[1]))))
                    if b < Fraction(y1) < d and max(a, min(x1, x2)) < min(c, max(x1, x2)):
                        entered.add(frame)
                self.assertEqual(entered, {0, 1, 2}, "bounding-box avoidance would erase the original L recess")
                self.assertEqual(layers, [tuple(items) for items in drawn.values()])
                self.assertEqual(self.window.canvas.transform(), view)
                self.assertEqual(self.state(), before)
                self.click(dialog, "Close")

    def test_narrow_or_ineligible_no_old_lines_and_unproved_report_is_rejected(self):
        shape = ((12, 11), (40, 11), (40, 19), (38.125, 19), (38.125, 35), (12, 35))
        outer, island, _ = self.scene(_NEAR, shape)
        good_outer, good, _ = self.scene(_NEAR, _L_ONE)
        circle = self.make_circle(_NEAR[0]+44, _NEAR[1]+39, 2)
        review = self.open()
        self.ready(review, outer, island)
        self.check(review)
        entry = self.widget(review, QPushButton, "OpenRecipe")
        self.assertTrue(entry.isVisible())
        extra = self.add_island(review, 2)
        extra.setEditText(circle)
        self.check(review)
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, review)
        self.assertTrue(entry.isHidden())
        before = self.state()
        dialog = self.enter(outer, island)
        self.prepare(dialog, _NEAR)
        self.click(dialog, "Preview")
        self.assertIn("原凹角", self.status(dialog))
        self.assertNotIn("有切线进入", self.status(dialog))
        self.assume_empty(dialog)

        dialog = self.enter(good_outer, good)
        self.prepare(dialog, _NEAR)
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        preview = self.c._engraving_region_toolpath_snapshot

        def unproved(**kwargs):
            model, report = preview(**kwargs)
            return model, report | {"concavity_scan_verified": False}

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=unproved):
            self.click(dialog, "Preview")
        self.assertIn("未证实", self.status(dialog))
        self.assertNotIn("有切线进入", self.status(dialog))
        self.assume_empty(dialog)
        self.assertEqual(self.state(), before)

    def test_input_aba_and_late_hide_retire_then_only_explicit_new_revision_may_preview(self):
        outer, island, _ = self.scene(_FAR, _L_TWO, reflected=True)
        before = self.state()
        dialog = self.enter(outer, island)
        self.prepare(dialog, _FAR)
        preview = self.c._engraving_region_toolpath_snapshot

        def late(**kwargs):
            result = preview(**kwargs)
            x = self.field(dialog, QLineEdit, "OriginX")
            value = x.text()
            x.setText("2")
            x.setText(value)
            return result

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=late):
            self.click(dialog, "Preview")
        self.assertEqual(self.status(dialog), "")
        self.assume_empty(dialog)
        self.click(dialog, "Inspect")

        def hidden(**kwargs):
            result = preview(**kwargs)
            dialog.hide()
            self.app.processEvents()
            return result

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=hidden):
            self.click(dialog, "Preview")
        dialog.show()
        self.app.processEvents()
        self.assume_empty(dialog)
        self.assertEqual(self.state(), before)
        # Hidden in-flight work is retired. A freshly invoked command explicitly checks again.
        dialog = self.enter(outer, island)
        self.prepare(dialog, _FAR)
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([island], (.125, 0), **self.c.guard())
        self.assume_empty(dialog)
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])
