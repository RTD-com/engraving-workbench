"""The original region menu only paints bound, verified cut paths for the two L arms."""

from collections import defaultdict
from fractions import Fraction as F
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QTabWidget

import test_engraving_region_recipe as recipes
import test_engraving_region_review_desktop as review
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as paired

_MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
_TITLE = "正交 L 外框与矩形岛离线配方"
_NEAR = (4.125, -8.375)
_FAR = (514_967.25, -672_871.5)
_RIM = ((0, 0), (69, 0), (69, 25.25), (29, 25.25), (29, 56), (0, 56))
_ISLAND = ((9.125, 33.25), (21.875, 33.25), (21.875, 44.625), (9.125, 44.625))
_NARROW = ((9.125, 33.25), (25.125, 33.25), (25.125, 44.625), (9.125, 44.625))


class S18OrthogonalLPerimeterDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = review.EngravingRegionReviewDesktopTests.setUp
    open = review.EngravingRegionReviewDesktopTests.open
    action = review.EngravingRegionReviewDesktopTests.action
    polygon = review.EngravingRegionReviewDesktopTests.polygon
    make_circle = review.EngravingRegionReviewDesktopTests.make_circle
    fields = review.EngravingRegionReviewDesktopTests.fields
    ready = review.EngravingRegionReviewDesktopTests.ready
    check = review.EngravingRegionReviewDesktopTests.check
    add_island = review.EngravingRegionReviewDesktopTests.add_island
    widget = staticmethod(review.EngravingRegionReviewDesktopTests.widget)
    state = review.EngravingRegionReviewDesktopTests.state
    field = staticmethod(single.S18RectangularIslandRecipeDesktopTests.field)
    click = single.S18RectangularIslandRecipeDesktopTests.click
    status = single.S18RectangularIslandRecipeDesktopTests.status
    fill = single.S18RectangularIslandRecipeDesktopTests.fill
    overlay = single.S18RectangularIslandRecipeDesktopTests.overlay
    mcp_steps = paired.S18TwoRectangularIslandsDesktopTests.mcp_steps

    def scene(self, anchor, *, mirrored=False, shape=_ISLAND):
        def point(x, y):
            tx, ty = (72-x, 58-y) if mirrored else (x, y)
            return anchor[0]+tx, anchor[1]+ty

        rim = self.polygon([point(*p) for p in (_RIM[::-1] if mirrored else _RIM)])
        island = self.polygon([point(*p) for p in (shape if mirrored else shape[::-1])])
        sections = (((0, 25.25), (29, 56)), ((29, 0), (69, 25.25)), ((29, 25.25), (69, 56)))
        return rim, island, tuple(tuple(point(*p) for p in section) for section in sections)

    def enter(self, rim, island):
        panel = self.open()
        action = self.widget(panel, QPushButton, "OpenRecipe")
        self.assertEqual(tuple(box.currentText() for box in self.fields(panel)), ("", ""))
        self.assertTrue(action.isHidden())
        self.ready(panel, rim, island)
        self.assertTrue(action.isHidden())
        self.check(panel)
        self.assertIn("正交 L 外框与单个矩形岛", self.widget(panel, QLabel, "Candidate").text())
        self.assertTrue(action.isVisible())
        self.assertEqual(action.text(), _TITLE + "…")
        QTest.mouseClick(action, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "rectangularIslandRecipeDialog")
        self.assertEqual(dialog.windowTitle(), _TITLE + "（只读）")
        return dialog

    def prepare(self, dialog, origin):
        self.fill(dialog, OriginX=str(origin[0]), OriginY=str(origin[1]), Left="-9", Bottom="-8", Right="81", Top="72")
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertIn("尚未计算刀路", self.status(dialog))
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled())

    def public_request(self, rim, island, origin):
        params = recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=4)
        params.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        params["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-9, -8, 81, 72], "thickness_mm": 6.25}
        params["tool"]["tool_id"] = "desk-tool"
        params["frame"]["frame_id"] = "desk-frame"
        context, result = recipes.EngravingRegionRecipeTests.guard(self, rim, [island])
        self.assertEqual(result["s18_candidate_mode"], _MODE)
        config = self.c.inspect_engraving_region_recipe(recipe=params, **context)
        return context | {"recipe": params, "recipe_hash": config["recipe_hash"]}

    def empty(self, dialog):
        self.assertEqual(self.overlay(), ())
        layer = self.field(dialog, QComboBox, "Layer")
        self.assertFalse(layer.isEnabled())
        self.assertEqual(layer.count(), 0)
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())

    def test_action_draws_actual_frozen_mcp_cut_only_per_depth_and_both_real_outer_arms(self):
        for anchor, mirrored in ((_NEAR, False), (_FAR, True)):
            with self.subTest(anchor=anchor, mirrored=mirrored):
                origin = (anchor[0]+.25, anchor[1]-1.5)
                rim, island, regions = self.scene(anchor, mirrored=mirrored)
                unselected = self.make_circle(anchor[0]+13, anchor[1]+16, 1.25)
                self.c.select_entities([unselected])
                before, view = self.state(), self.window.canvas.transform()
                dialog = self.enter(rim, island)
                self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                                 [f'正交 L 外框 ID "{rim}"', f'矩形保留岛 ID "{island}"'])
                self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
                self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
                tabs = dialog.findChild(QTabWidget, "rectangularIslandProbeTabs")
                self.assertIsNotNone(tabs)
                self.assertFalse(tabs.isTabEnabled(1))
                scope = self.field(dialog, QLabel, "Scope").text()
                self.assertIn("真实 L 外框的缺角与原矩形岛", scope)
                self.assertIn("可能留余料，不保证完整覆盖", scope)
                self.empty(dialog)
                frozen = []
                actual = self.c._engraving_region_toolpath_snapshot

                def freeze(**kwargs):
                    self.field(dialog, QPushButton, "Preview").clicked.emit()  # no duplicate preview during busy
                    outcome = actual(**kwargs)
                    frozen.append(outcome[1])
                    return outcome

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=freeze) as calculate:
                    self.click(dialog, "Inspect")
                    self.assertIn("离线试算值声明", self.status(dialog))
                    self.prepare(dialog, origin)
                    calculate.assert_not_called()
                    self.assertEqual(self.overlay(), ())
                    self.click(dialog, "Preview")
                    self.assertIn("两条原臂延伸区各有切线，不代表完整覆盖", self.status(dialog))
                    self.assertIn("不显示虚拟连接", self.status(dialog))
                    combo = self.field(dialog, QComboBox, "Layer")
                    self.assertEqual(combo.count(), 3)
                    rendered = []
                    for index, depth in enumerate((-.75, -1.5, -1.625)):
                        self.assertIn(f"Z {depth:g} mm", combo.itemText(index))
                        combo.setCurrentIndex(index)
                        rendered.append(self.overlay())
                args = self.public_request(rim, island, origin)
                calculate.assert_called_once_with(**args)
                mcp, moves = self.mcp_steps(args)
                self.assertEqual(frozen[0]["model_hash"], mcp["model_hash"])
                self.assertTrue(mcp["both_outer_arms_scanned"] and mcp["residual_material_possible"])
                self.assertFalse(mcp["coverage_verified"] or mcp["machine_ready"])
                self.assertTrue(any(step["motion"] == "connect" for step in moves))
                wanted, witnesses = defaultdict(list), set()
                for step in moves:
                    if step["motion"] != "cut":
                        continue
                    x1, y1, _ = step["start_mm"]
                    x2, y2, _ = step["end_mm"]
                    ax, bx, y = F(x1+origin[0]), F(x2+origin[0]), F(y1+origin[1])
                    level = step["path_ref"][0]
                    wanted[level].append(((float(ax), -float(y)), (float(bx), -(y2+origin[1]))))
                    for i, ((u, v), (w, t)) in enumerate(regions):
                        x_low, x_high, y_low, y_high = (min(u, w), max(u, w), min(v, t), max(v, t))
                        if F(y_low) < y < F(y_high) and max(F(x_low), min(ax, bx)) < min(F(x_high), max(ax, bx)):
                            self.assertNotEqual(i, 2, "no cut can enter the excluded corner")
                            witnesses.add((level, i))
                self.assertEqual(witnesses, {(layer, arm) for layer in range(3) for arm in range(2)})
                self.assertEqual(rendered, [tuple(segments) for segments in wanted.values()])
                self.assertEqual(self.window.canvas.transform(), view)
                self.assertEqual(self.state(), before)
                self.click(dialog, "Close")
                self.assertEqual(self.overlay(), ())

    def test_wrong_roles_or_mixed_scope_and_narrow_or_unbound_results_never_draw(self):
        rim, island, _ = self.scene(_NEAR)
        bad_rim, bad_island, _ = self.scene(_NEAR, shape=_NARROW)
        circle = self.make_circle(_NEAR[0]+13, _NEAR[1]+16, 1.25)
        panel = self.open()
        self.ready(panel, island, rim)
        self.check(panel)
        entry = self.widget(panel, QPushButton, "OpenRecipe")
        self.assertTrue(entry.isHidden())
        self.ready(panel, rim, island)
        self.check(panel)
        self.assertTrue(entry.isVisible())
        extra = self.add_island(panel, 2)
        extra.setEditText(circle)
        self.check(panel)
        entry.clicked.emit()
        self.assertTrue(entry.isHidden())
        self.assertIs(self.window._operation_form, panel)

        panel = self.open()
        self.ready(panel, rim, island)
        inspect = self.c.inspect_engraving_region

        def wrong_source(*args, **kwargs):
            report = inspect(*args, **kwargs)
            return report | {"perimeter": report["perimeter"] | {"entity_id": island}}

        with patch.object(self.c, "inspect_engraving_region", side_effect=wrong_source):
            self.check(panel)
        self.assertTrue(self.widget(panel, QPushButton, "OpenRecipe").isHidden())
        self.assertIn("不属于当前", self.widget(panel, QLabel, "Result").text())

        before = self.state()
        dialog = self.enter(bad_rim, bad_island)
        self.prepare(dialog, _NEAR)
        self.click(dialog, "Preview")
        self.assertIn("原缺角", self.status(dialog))
        self.empty(dialog)

        dialog = self.enter(rim, island)
        self.fill(dialog, OriginX=str(_NEAR[0]), OriginY=str(_NEAR[1]), Left="-9", Bottom="-8", Right="81", Top="72")
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        real_review = self.c.inspect_engraving_region_recipe

        def wrong_recipe(**kwargs):
            return real_review(**kwargs) | {"entity_ids": [island, rim]}

        with patch.object(self.c, "inspect_engraving_region_recipe", side_effect=wrong_recipe):
            self.click(dialog, "Inspect")
        self.assertIn("配方核对不属于当前", self.status(dialog))
        self.empty(dialog)
        actual = self.c._engraving_region_toolpath_snapshot
        for fields, reason in (({"both_outer_arms_scanned": False}, "两条原臂"),
                               ({"region_hash": "a"*64}, "不属于当前")):
            self.prepare(dialog, _NEAR)
            self.click(dialog, "Preview")
            self.assertTrue(self.overlay())

            def inconsistent(**kwargs):
                operation, report = actual(**kwargs)
                return operation, report | fields

            with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=inconsistent):
                self.click(dialog, "Preview")
            self.assertIn(reason, self.status(dialog))
            self.empty(dialog)
        self.assertEqual(self.state(), before)

    def test_input_aba_hidden_revision_and_command_switch_retire_actual_new_overlay(self):
        rim, island, _ = self.scene(_FAR, mirrored=True)
        before = self.state()
        dialog = self.enter(rim, island)
        self.prepare(dialog, _FAR)
        actual = self.c._engraving_region_toolpath_snapshot

        def input_aba(**kwargs):
            saved = actual(**kwargs)
            x = self.field(dialog, QLineEdit, "OriginX")
            original = x.text()
            x.setText("2")
            x.setText(original)
            return saved

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=input_aba):
            self.click(dialog, "Preview")
        self.assertEqual(self.status(dialog), "")
        self.empty(dialog)
        self.click(dialog, "Inspect")

        def hidden(**kwargs):
            saved = actual(**kwargs)
            dialog.hide()
            dialog.show()
            self.app.processEvents()
            return saved

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=hidden):
            self.click(dialog, "Preview")
        self.empty(dialog)
        self.assertEqual(self.state(), before)

        dialog = self.enter(rim, island)
        self.prepare(dialog, _FAR)
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([island], (.125, 0), **self.c.guard())
        self.empty(dialog)
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])
