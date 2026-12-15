"""Real Qt review of one L perimeter with exactly two ordered rectangular islands."""
from collections import defaultdict
from fractions import Fraction as F
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton

import test_engraving_region_recipe as recipes
import test_engraving_region_review_desktop as review
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as paired

_MODE = "orthogonal_l_perimeter_two_rectangular_islands_pocket"
_TITLE = "正交 L 外框与双矩形岛离线配方"
_NEAR = (4.125, -18.375)
_FAR = (627_141.625, -473_939.25)
_RIM = ((0., 0.), (81.75, 0.), (81.75, 29.625), (32.875, 29.625), (32.875, 60.75), (0., 60.75))
_RECTANGLES = ((9.125, 9.75, 20.5, 22.125), (49.375, 11.25, 67.25, 23.625))
_NARROW = ((9.125, 9.75, 20.5, 22.125), (24.5, 11.25, 67.25, 23.625))
_REGIONS = ((0., 29.625, 32.875, 60.75), (32.875, 0., 81.75, 29.625), (32.875, 29.625, 81.75, 60.75))


class S18OrthogonalLPerimeterTwoDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = review.EngravingRegionReviewDesktopTests.setUp
    open = review.EngravingRegionReviewDesktopTests.open
    action = review.EngravingRegionReviewDesktopTests.action
    polygon = review.EngravingRegionReviewDesktopTests.polygon
    make_circle = review.EngravingRegionReviewDesktopTests.make_circle
    fields = review.EngravingRegionReviewDesktopTests.fields
    check = review.EngravingRegionReviewDesktopTests.check
    add_island = review.EngravingRegionReviewDesktopTests.add_island
    widget = staticmethod(review.EngravingRegionReviewDesktopTests.widget)
    state = review.EngravingRegionReviewDesktopTests.state
    field = staticmethod(single.S18RectangularIslandRecipeDesktopTests.field)
    click = single.S18RectangularIslandRecipeDesktopTests.click
    status = single.S18RectangularIslandRecipeDesktopTests.status
    fill = single.S18RectangularIslandRecipeDesktopTests.fill
    overlay = single.S18RectangularIslandRecipeDesktopTests.overlay
    selectors = paired.S18TwoRectangularIslandsDesktopTests.selectors
    mcp_steps = paired.S18TwoRectangularIslandsDesktopTests.mcp_steps

    def scene(self, anchor=_NEAR, *, mirrored=False, boxes=_RECTANGLES):
        def point(x, y):
            tx, ty = (86-x, 66-y) if mirrored else (x, y)
            return anchor[0]+tx, anchor[1]+ty

        def rectangle(a, b, c, d):
            return (point(a, b), point(a, d), point(c, d), point(c, b))

        rim = self.polygon(tuple(point(x, y) for x, y in (_RIM[::-1] if mirrored else _RIM)))
        ids = [self.polygon(rectangle(*extent)) for extent in boxes][::-1]
        circle = self.make_circle(*point(16, 41), 1.25)
        regions = tuple(tuple(map(F, pt)) for extent in _REGIONS for pt in rectangle(*extent)[::2])
        return rim, ids, circle, tuple(zip(regions[::2], regions[1::2], strict=True))

    def from_review(self, panel, entry):
        self.check(panel)
        self.assertIn("正交 L 外框与两个矩形岛", self.widget(panel, QLabel, "Candidate").text())
        details = self.widget(panel, QPlainTextEdit, "PairDetails")
        self.assertTrue(details.isVisible())
        self.assertIn("相离", details.toPlainText())
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), _TITLE + "…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), _TITLE + "（只读）")
        return dialog

    def enter(self, rim, ids):
        panel, _, entry = self.selectors(rim, ids)
        return self.from_review(panel, entry)

    def prepare(self, dialog, origin):
        self.fill(dialog, OriginX=str(origin[0]), OriginY=str(origin[1]), Left="-9", Bottom="-8", Right="97", Top="77")
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertIn("尚未计算刀路", self.status(dialog))
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled())

    def args(self, rim, ids, origin):
        recipe = recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=4)
        recipe.update(stepover_mm=2, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        recipe["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-9, -8, 97, 77], "thickness_mm": 6.25}
        recipe["tool"]["tool_id"] = "desk-tool"
        recipe["frame"]["frame_id"] = "desk-frame"
        context, region = recipes.EngravingRegionRecipeTests.guard(self, rim, ids)
        self.assertEqual(region["s18_candidate_mode"], _MODE)
        report = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)
        return context | {"recipe": recipe, "recipe_hash": report["recipe_hash"]}

    def empty(self, dialog):
        layer = self.field(dialog, QComboBox, "Layer")
        self.assertEqual((self.overlay(), layer.count(), layer.isEnabled()), ((), 0, False))
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())

    def test_actual_menu_renders_exact_mcp_three_span_rows_for_each_depth_without_recalculation(self):
        for anchor, mirror in ((_NEAR, False), (_FAR, True)):
            with self.subTest(anchor=anchor, mirror=mirror):
                origin = (anchor[0]+.25, anchor[1]-1.5)
                rim, ids, unrelated, regions = self.scene(anchor, mirrored=mirror)
                self.c.select_entities([unrelated, ids[1]])
                before, view = self.state(), self.window.canvas.transform()
                panel, _, entry = self.selectors(rim, ids)
                dialog = self.from_review(panel, entry)
                self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                                 [f'正交 L 外框 ID "{rim}"', *(f'矩形保留岛 {i} ID "{key}"' for i, key in enumerate(ids, 1))])
                self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
                self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
                probes = dialog.findChild(QPushButton, "rectangularIslandProbeToggle")
                self.assertFalse(probes.isEnabled())
                scope = self.field(dialog, QLabel, "Scope").text()
                self.assertIn("真实 L 外框的缺角与两个原矩形岛", scope)
                self.assertIn("可能留余料，不保证完整覆盖", scope)
                self.assertIn("未验证可加工", scope)
                self.empty(dialog)
                actual, frozen = self.c._engraving_region_toolpath_snapshot, []

                def capture(**kwargs):
                    self.field(dialog, QPushButton, "Preview").clicked.emit()
                    outcome = actual(**kwargs)
                    frozen.append(outcome[1])
                    return outcome

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=capture) as snapshot:
                    self.click(dialog, "Inspect")
                    self.assertIn("图纸工件原点", self.status(dialog))
                    self.prepare(dialog, origin)
                    snapshot.assert_not_called()
                    self.assertEqual(self.overlay(), ())
                    self.click(dialog, "Preview")
                    self.assertIn("两条原臂延伸区和每个原矩形岛的两侧", self.status(dialog))
                    self.assertIn("不显示虚拟连接", self.status(dialog))
                    self.assertTrue(probes.isEnabled())
                    layer = self.field(dialog, QComboBox, "Layer")
                    self.assertEqual(layer.count(), 3)
                    for i, depth in enumerate((-.75, -1.5, -1.625)):
                        self.assertIn(f"Z {depth:g} mm", layer.itemText(i))
                    rendered = []
                    for i in range(layer.count()):
                        layer.setCurrentIndex(i)
                        rendered.append(self.overlay())
                wanted = self.args(rim, ids, origin)
                snapshot.assert_called_once_with(**wanted)
                mcp, steps = self.mcp_steps(wanted)
                self.assertEqual(mcp["two_sided_island_scan_verified_ids"], ids)
                self.assertEqual(mcp["model_hash"], frozen[0]["model_hash"])
                self.assertTrue(mcp["both_outer_arms_scanned"] and mcp["residual_material_possible"])
                self.assertFalse(mcp["coverage_verified"] or mcp["machine_ready"])
                self.assertTrue(any(step["motion"] == "connect" for step in steps))

                lines, rows, arms = defaultdict(list), defaultdict(int), set()
                for motion in steps:
                    if motion["motion"] != "cut":
                        continue
                    a, b = (tuple(F(v+t) for v, t in zip(motion[key][:2], origin, strict=True)) for key in ("start_mm", "end_mm"))
                    self.assertEqual(a[1], b[1])
                    i = motion["path_ref"][0]
                    rows[i, a[1]] += 1
                    lines[i].append(((float(a[0]), -float(a[1])), (float(b[0]), -float(b[1]))))
                    for j, (lo, hi) in enumerate(regions):
                        x, X = sorted((lo[0], hi[0]))
                        y, Y = sorted((lo[1], hi[1]))
                        if y < a[1] < Y and max(x, min(a[0], b[0])) < min(X, max(a[0], b[0])):
                            self.assertNotEqual(j, 2, "the omitted native notch cannot have a drawn cut")
                            arms.add((i, j))
                self.assertEqual({i for (i, _), count in rows.items() if count == 3}, {0, 1, 2})
                self.assertEqual(arms, {(i, j) for i in range(3) for j in range(2)})
                self.assertEqual(rendered, [tuple(items) for items in lines.values()])
                self.assertEqual(self.window.canvas.transform(), view)
                self.assertEqual(self.state(), before)
                self.click(dialog, "Close")
                self.assertEqual(self.overlay(), ())

    def test_exact_order_and_source_are_required_for_each_gate_and_no_fallback_is_drawn(self):
        rim, ids, circle, _ = self.scene()
        narrow_rim, narrow_ids, _, _ = self.scene(boxes=_NARROW)
        before = self.state()
        panel, second, entry = self.selectors(rim, ids)
        self.check(panel)
        self.assertTrue(entry.isVisible())
        second.setEditText(ids[0])
        self.assertFalse(self.widget(panel, QPushButton, "Check").isEnabled())
        self.assertTrue(entry.isHidden())
        second.setEditText(circle)
        self.check(panel)
        self.assertTrue(entry.isHidden())
        second.setEditText(ids[1])
        self.assertTrue(entry.isHidden())
        raw_region = self.c.inspect_engraving_region

        def reverse_pair(*args, **kwargs):
            region = raw_region(*args, **kwargs)
            return region | {"pairs": [{"island_ids": ids[::-1], "relation": "separate"}]}

        with patch.object(self.c, "inspect_engraving_region", side_effect=reverse_pair):
            self.check(panel)
        self.assertTrue(entry.isHidden())
        self.assertIn("按指定顺序", self.widget(panel, QLabel, "Result").text())
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, panel)

        dialog = self.enter(narrow_rim, narrow_ids)
        self.prepare(dialog, _NEAR)
        self.click(dialog, "Preview")
        self.assertIn("未生成刀路", self.status(dialog))
        self.empty(dialog)
        dialog = self.enter(rim, ids)
        self.prepare(dialog, _NEAR)
        raw_recipe = self.c.inspect_engraving_region_recipe

        def swap_recipe(**kwargs):
            return raw_recipe(**kwargs) | {"entity_ids": [rim, *ids[::-1]]}

        with patch.object(self.c, "inspect_engraving_region_recipe", side_effect=swap_recipe):
            self.click(dialog, "Inspect")
        self.assertIn("配方核对不属于当前", self.status(dialog))
        self.empty(dialog)

        actual = self.c._engraving_region_toolpath_snapshot
        for amendments, text in (
            ({"island_ids": ids[::-1]}, "不属于当前"),
            ({"two_sided_island_scan_verified_ids": ids[:1]}, "按指定 ID 顺序"),
            ({"two_sided_island_scan_verified_ids": ids[::-1]}, "按指定 ID 顺序"),
            ({"both_outer_arms_scanned": False}, "两条原臂"),
            ({"model_hash": "a"*64}, "预览摘要不符"),
        ):
            with self.subTest(amendments=amendments):
                self.prepare(dialog, _NEAR)
                self.click(dialog, "Preview")
                self.assertTrue(self.overlay())

                def bad(**kwargs):
                    op, report = actual(**kwargs)
                    return op, report | amendments

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=bad):
                    self.click(dialog, "Preview")
                self.assertIn(text, self.status(dialog))
                self.empty(dialog)
        self.assertEqual(self.state(), before)

    def test_edited_hidden_and_revised_work_cannot_leave_behind_late_cuts(self):
        rim, ids, _, _ = self.scene(_FAR, mirrored=True)
        before = self.state()
        dialog = self.enter(rim, ids)
        actual = self.c._engraving_region_toolpath_snapshot

        def input_aba(**kwargs):
            result = actual(**kwargs)
            field = self.field(dialog, QLineEdit, "OriginX")
            original = field.text()
            field.setText("2")
            field.setText(original)
            return result

        def hidden(**kwargs):
            result = actual(**kwargs)
            dialog.hide()
            dialog.show()
            self.app.processEvents()
            return result

        for interrupted in (input_aba, hidden):
            self.prepare(dialog, _FAR)
            with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=interrupted):
                self.click(dialog, "Preview")
            self.assertEqual(self.status(dialog), "")
            self.empty(dialog)
        self.assertEqual(self.state(), before)
        self.prepare(dialog, _FAR)
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([ids[-1]], (.125, 0), **self.c.guard())
        self.empty(dialog)
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])
