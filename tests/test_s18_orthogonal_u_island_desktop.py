"""U keepout through the actual machining menu and registered MCP, with public synthetic shapes."""

from collections import defaultdict
from dataclasses import replace
from fractions import Fraction as F
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QTabWidget

import test_engraving_region_recipe as recipe_tests
import test_engraving_region_review_desktop as review_tests
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as paired

_MODE = "orthogonal_u_island_pocket"
_TITLE = "正交 U 岛离线配方"


class S18OrthogonalUIslandDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = review_tests.EngravingRegionReviewDesktopTests.setUp
    open = review_tests.EngravingRegionReviewDesktopTests.open
    action = review_tests.EngravingRegionReviewDesktopTests.action
    polygon = review_tests.EngravingRegionReviewDesktopTests.polygon
    make_circle = review_tests.EngravingRegionReviewDesktopTests.make_circle
    fields = review_tests.EngravingRegionReviewDesktopTests.fields
    ready = review_tests.EngravingRegionReviewDesktopTests.ready
    check = review_tests.EngravingRegionReviewDesktopTests.check
    add_island = review_tests.EngravingRegionReviewDesktopTests.add_island
    widget = staticmethod(review_tests.EngravingRegionReviewDesktopTests.widget)
    state = review_tests.EngravingRegionReviewDesktopTests.state
    field = staticmethod(single.S18RectangularIslandRecipeDesktopTests.field)
    click = single.S18RectangularIslandRecipeDesktopTests.click
    status = single.S18RectangularIslandRecipeDesktopTests.status
    overlay = single.S18RectangularIslandRecipeDesktopTests.overlay
    mcp_steps = paired.S18TwoRectangularIslandsDesktopTests.mcp_steps

    def scene(self, *, far=False, narrow=False, closed=True):
        x, y = (653_719.625, -571_942.875) if far else (2.375, -5.125)

        def place(u, v):
            return x+(80-u if far else u), y+(67-v if far else v)

        rim = [(0, 0), (78, 0), (78, 64), (0, 64)]
        mouth = (24.25, 28.125 if narrow else (45.375 if far else 43.875))
        bottom, top = (31.125 if far else 27.625), (49.875 if far else 47.625)
        vertices = [(12.5, 11.75), (57.25, 11.75), (57.25, top), (mouth[1], top),
                    (mouth[1], bottom), (mouth[0], bottom), (mouth[0], top), (12.5, top)]
        outer, inner = [list(map(lambda pt: place(*pt), shape)) for shape in (rim, vertices)]
        if far:
            path = self.folder / "公开合成 U 图.dxf"
            doc = ezdxf.new("R12")
            model = doc.modelspace()
            doc.layers.new("Perimeter")
            doc.layers.new("Keepout")
            model.add_polyline2d(inner[3:]+inner[:3], close=closed, dxfattribs={"layer": "Keepout"})
            model.add_polyline2d(outer[::-1], close=True, dxfattribs={"layer": "Perimeter"})
            doc.saveas(path)
            self.c.import_dxf(str(path), source_unit="mm", **self.c.guard())
            rows = {row["layer"]: row["id"] for row in self.c.list_entities(**self.c.guard())["entities"]}
            ids = rows["Perimeter"], rows["Keepout"]
        else:
            ids = self.polygon(outer), self.polygon(inner, closed=closed)
        a, b = place(mouth[0], bottom), place(mouth[1], top)
        u, v = sorted((a[0], b[0])), sorted((a[1], b[1]))
        return ids, (u[0], v[0], u[1], v[1]), (x+.25, y-1.5)

    def enter(self, ids):
        panel = self.open()
        entry = self.widget(panel, QPushButton, "OpenRecipe")
        self.assertEqual(tuple(box.currentText() for box in self.fields(panel)), ("", ""))
        self.assertTrue(entry.isHidden())
        self.ready(panel, *ids)
        self.assertTrue(entry.isHidden())
        self.check(panel)
        self.assertIn("矩形外框与单个正交 U 岛", self.widget(panel, QLabel, "Candidate").text())
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), _TITLE + "…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "rectangularIslandRecipeDialog")
        self.assertEqual(dialog.windowTitle(), _TITLE + "（只读）")
        self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(),
                         [f'矩形外框 ID "{ids[0]}"', f'正交 U 保留岛 ID "{ids[1]}"'])
        return dialog

    def configured(self, dialog, ids, origin):
        params = recipe_tests.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=4.125)
        params.update(stepover_mm=3.125, depth_mm=1.625, max_stepdown_mm=.75, safety_z_mm=3.5)
        params["stock"] = {"stock_id": "desk-stock", "bounds_work_mm": [-5, -3, 84, 76], "thickness_mm": 6.25}
        params["tool"]["tool_id"] = "desk-tool"
        params["frame"]["frame_id"] = "desk-frame"
        values = single._VALUES | {"OriginX": origin[0], "OriginY": origin[1], "Left": -5, "Bottom": -3,
                                   "Right": 84, "Top": 76, "Diameter": 4.125, "Stepover": 3.125}
        for key, value in values.items():
            self.field(dialog, QLineEdit, key).setText(str(value))
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        context, result = recipe_tests.EngravingRegionRecipeTests.guard(self, ids[0], [ids[1]])
        self.assertEqual(result["s18_candidate_mode"], _MODE)
        checked = self.c.inspect_engraving_region_recipe(recipe=params, **context)
        return context | {"recipe": params, "recipe_hash": checked["recipe_hash"]}

    def empty(self, dialog):
        self.assertEqual(self.overlay(), ())
        layer = self.field(dialog, QComboBox, "Layer")
        self.assertEqual(layer.count(), 0)
        self.assertFalse(layer.isEnabled())
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())

    def _assert_frozen_mcp_cuts_in_true_u_channel(self, *, far):
        ids, notch, origin = self.scene(far=far)
        other = self.make_circle(origin[0]+6, origin[1]+7, 1.5)
        self.c.select_entities([other])
        before, view = self.state(), self.window.canvas.transform()
        dialog = self.enter(ids)
        self.assertTrue(all(not self.field(dialog, QLineEdit, key).text() for key in single._VALUES))
        self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
        self.assertIsNone(dialog.findChild(QTabWidget, "rectangularIslandProbeTabs"))
        scope = self.field(dialog, QLabel, "Scope").text()
        for item in ("底部和两条原臂", "可能留余料", "不保证完整覆盖", "未验证可加工"):
            self.assertIn(item, scope)
        snapshot = self.c._engraving_region_toolpath_snapshot
        results = []

        def once(**kwargs):
            self.field(dialog, QPushButton, "Preview").clicked.emit()
            outcome = snapshot(**kwargs)
            results.append(outcome[1])
            return outcome

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=once) as called:
            self.click(dialog, "Inspect")
            self.assertIn("离线试算值声明", self.status(dialog))
            self.empty(dialog)
            req = self.configured(dialog, ids, origin)
            self.click(dialog, "Inspect")
            self.assertIn("尚未计算刀路", self.status(dialog))
            self.assertEqual(self.overlay(), ())
            called.assert_not_called()
            self.click(dialog, "Preview")
            self.assertIn("实际切线进入 U 岛原凹道，不代表完整覆盖", self.status(dialog))
            self.assertIn("不显示虚拟连接", self.status(dialog))
            layers = self.field(dialog, QComboBox, "Layer")
            self.assertEqual(layers.count(), 3)
            shown = []
            for i, depth in enumerate((-.75, -1.5, -1.625)):
                self.assertIn(f"Z {depth:g} mm", layers.itemText(i))
                layers.setCurrentIndex(i)
                shown.append(self.overlay())
            called.assert_called_once_with(**req)
        mcp, steps = self.mcp_steps(req)
        self.assertEqual(results[0]["model_hash"], mcp["model_hash"])
        self.assertTrue(mcp["channel_scan_verified"])
        self.assertFalse(mcp["coverage_verified"] or mcp["machine_ready"])
        self.assertTrue(any(m["motion"] == "connect" for m in steps))
        a, b, c, d = map(F, notch)
        drawn, entered = defaultdict(list), set()
        for step in steps:
            if step["motion"] != "cut":
                continue
            x1, y1, _ = step["start_mm"]
            x2, y2, _ = step["end_mm"]
            group = step["path_ref"][0]
            x1, y1 = x1+origin[0], y1+origin[1]
            x2, y2 = x2+origin[0], y2+origin[1]
            drawn[group].append(((x1, -y1), (x2, -y2)))
            if b < F(y1) == F(y2) < d and max(a, min(x1, x2)) < min(c, max(x1, x2)):
                entered.add(group)
        self.assertEqual(entered, {0, 1, 2}, "a bbox-only result cannot contain these channel cuts")
        self.assertEqual(shown, [tuple(drawn[i]) for i in range(3)])
        self.assertEqual(self.window.canvas.transform(), view)
        self.assertEqual(self.state(), before)
        self.click(dialog, "Close")
        self.assertEqual(self.overlay(), ())

    def test_near_explicit_menu_and_layers_match_frozen_mcp_cuts_in_true_u_channel(self):
        self._assert_frozen_mcp_cuts_in_true_u_channel(far=False)

    def test_far_mirrored_r12_layers_match_same_frozen_mcp_cuts_in_true_u_channel(self):
        self._assert_frozen_mcp_cuts_in_true_u_channel(far=True)

    def test_explicit_ownership_and_bad_snapshot_or_narrow_channel_never_leave_lines(self):
        ids, _, origin = self.scene()
        narrow, _, narrow_origin = self.scene(narrow=True)
        opened, _, _ = self.scene(closed=False)
        circle = self.make_circle(14, 51, 2)
        panel = self.open()
        entry = self.widget(panel, QPushButton, "OpenRecipe")
        self.ready(panel, *opened)
        self.check(panel)
        self.assertIn("不会自动闭合", self.widget(panel, QLabel, "Result").text())
        self.assertTrue(entry.isHidden())
        self.ready(panel, *ids)
        self.check(panel)
        self.assertTrue(entry.isVisible())
        island = self.fields(panel)[1]
        island.setEditText(circle)
        island.setEditText(ids[1])
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, panel)
        self.assertTrue(entry.isHidden())
        self.check(panel)
        self.add_island(panel, 2).setEditText(circle)
        self.check(panel)
        entry.clicked.emit()
        self.assertIs(self.window._operation_form, panel)
        self.assertTrue(entry.isHidden())
        before = self.state()
        dialog = self.enter(narrow)
        self.configured(dialog, narrow, narrow_origin)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertIn("凹道", self.status(dialog))
        self.assertNotIn("实际切线进入", self.status(dialog))
        self.empty(dialog)

        dialog = self.enter(ids)
        req = self.configured(dialog, ids, origin)
        actual, reviewed = self.c._engraving_region_toolpath_snapshot(**req)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        for changes, wording in (({"island_ids": [circle]}, "不属于当前"),
                                 ({"channel_scan_verified": False}, "未取得"),
                                 ({"keepout_buffer": "bbox"}, "未取得")):
            with self.subTest(changes=changes):
                self.click(dialog, "Inspect")
                with patch.object(self.c, "_engraving_region_toolpath_snapshot", return_value=(actual, reviewed | changes)):
                    self.click(dialog, "Preview")
                self.assertIn(wording, self.status(dialog))
                self.empty(dialog)
        steps = list(actual.steps)
        last_cut = max(i for i, step in enumerate(steps) if step.motion == "cut")
        step = steps[last_cut]
        steps[last_cut] = replace(step, end=(step.end[0]+.125, *step.end[1:]))
        damaged = replace(actual, steps=tuple(steps))
        self.click(dialog, "Inspect")
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", return_value=(damaged, reviewed)):
            self.click(dialog, "Preview")
        self.assertIn("与当前离线模型摘要不符", self.status(dialog))
        self.empty(dialog)
        self.assertEqual(self.state(), before)

    def test_late_edit_and_hide_cannot_restore_layers_then_current_revision_can_retry(self):
        ids, _, origin = self.scene()
        before = self.state()
        dialog = self.enter(ids)
        req = self.configured(dialog, ids, origin)
        snapshot = self.c._engraving_region_toolpath_snapshot(**req)
        self.click(dialog, "Inspect")

        def edited(**_):
            box = self.field(dialog, QLineEdit, "OriginY")
            value = box.text()
            box.setText("1")
            box.setText(value)
            return snapshot

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=edited):
            self.click(dialog, "Preview")
        self.empty(dialog)
        self.assertEqual(self.status(dialog), "")
        self.click(dialog, "Inspect")

        def hidden(**_):
            dialog.hide()
            self.app.processEvents()
            return snapshot

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=hidden):
            self.click(dialog, "Preview")
        dialog.show()
        self.app.processEvents()
        self.empty(dialog)
        self.assertEqual(self.state(), before)
        dialog = self.enter(ids)
        self.configured(dialog, ids, origin)
        self.click(dialog, "Inspect")
        self.click(dialog, "Preview")
        self.assertTrue(self.overlay())
        self.c.move_entities([ids[1]], (.125, 0), **self.c.guard())
        self.empty(dialog)
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, dialog)
        self.assertEqual(self.overlay(), ())
        self.assertEqual(self.state()[-1], before[-1])
