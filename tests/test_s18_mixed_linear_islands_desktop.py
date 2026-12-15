"""Actual mixed-island QAction, explicit recipe and original finite row overlay."""

from collections import defaultdict
from dataclasses import replace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget

from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as region
import test_s18_mixed_linear_islands_recipe as core
import test_s18_rectangular_island_recipe_desktop as single
import test_s18_two_rectangular_islands_desktop as paired

_TITLE = "矩形与正交 L 混合岛离线配方"


class S18MixedIslandsDesktopTests(unittest.TestCase):
    setUpClass = classmethod(region.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    open = region.EngravingRegionReviewDesktopTests.open
    action = region.EngravingRegionReviewDesktopTests.action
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
    selectors = paired.S18TwoRectangularIslandsDesktopTests.selectors
    mcp_steps = paired.S18TwoRectangularIslandsDesktopTests.mcp_steps
    fixture = core.S18MixedLinearIslandsRecipeTests.fixture
    assign = core.S18MixedLinearIslandsRecipeTests.assign
    tool = core.S18MixedLinearIslandsRecipeTests.tool
    recipe = staticmethod(core.S18MixedLinearIslandsRecipeTests.recipe)
    configure = core.S18MixedLinearIslandsRecipeTests.configure

    def setUp(self):
        region.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.path = self.folder / "混合原生轮廓.dxf"
        self.server = make_server(self.workspace)

    def enter(self, panel, entry):
        self.assertFalse(self.widget(panel, QPushButton, "OpenChannels").isVisible())
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.text(), f"{_TITLE}…")
        QTest.mouseClick(entry, Qt.MouseButton.LeftButton)
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), f"{_TITLE}（只读）")
        self.assertIsNone(dialog.findChild(QTabWidget, "rectangularIslandProbeTabs"))
        self.assertIsNone(dialog.findChild(QPushButton, "rectangularIslandProbeToggle"))
        self.assertIsNone(dialog.findChild(QPushButton, "rectangularIslandCellToggle"))
        return dialog

    def clear_checks(self, dialog):
        for field in ("CutRow", "Layer"):
            combo = self.field(dialog, QComboBox, field)
            self.assertFalse(combo.isEnabled())
            self.assertEqual(combo.count(), 0)
        self.assertEqual(self.field(dialog, QLabel, "CutRowDetail").text(), "")
        self.assertFalse(self.field(dialog, QPushButton, "Preview").isEnabled())
        self.assertEqual(self.overlay(), ())

    def prepare(self, dialog, recipe):
        l,b,r,t = recipe["stock"]["bounds_work_mm"]
        x,y = recipe["frame"]["origin_drawing_xy_mm"]
        values = {"StockId": recipe["stock"]["stock_id"], "ToolId": recipe["tool"]["tool_id"],
                  "FrameId": recipe["frame"]["frame_id"], "Thickness": recipe["stock"]["thickness_mm"],
                  "Diameter": recipe["tool"]["diameter_mm"], "Depth": recipe["depth_mm"],
                  "Stepdown": recipe["max_stepdown_mm"], "SafeZ": recipe["safety_z_mm"], "Stepover": recipe["stepover_mm"],
                  "Left": l, "Bottom": b, "Right": r, "Top": t, "OriginX": x, "OriginY": y}
        self.fill(dialog, **{k: str(v) for k,v in values.items()})
        self.field(dialog, QCheckBox, "TrialSource").setChecked(True)
        self.click(dialog, "Inspect")
        self.assertTrue(self.field(dialog, QPushButton, "Preview").isEnabled(), self.status(dialog))
        self.assertIn("尚未计算刀路", self.status(dialog))
        self.assertEqual(self.overlay(), ())

    @staticmethod
    def painter_paths(motions, origin):
        ox, oy = origin
        return tuple(tuple((x+ox, -(y+oy)) for x,y,_ in (a["start_mm"],a["end_mm"])) for a in motions)

    def test_near_and_far_actual_r12_ordered_targets_and_mcp_three_spans_exactly_drawn(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                anchor = (597025.75, -423966.375) if mirror else (5.5, -7.125)
                transform = (lambda x,y: (-x,y)) if mirror else (lambda x,y: (x,y))
                ctx, review, (l_id, rectangle_id), (rim,*_) = self.fixture(transform, anchor, order_swapped=mirror)
                # Selection is deliberately unrelated to the authoritative selectors.
                unused, = [row["id"] for row in self.c.list_entities(**self.c.guard())["entities"] if row["layer"] == "Unused"]
                self.c.select_entities([unused])
                before, view = self.state(), self.window.canvas.transform()
                panel, _, entry = self.selectors(ctx["pocket_id"], ctx["island_ids"])
                with patch("engraving.engraving_region_panel._OrthogonalChannelPanel.bind",
                           side_effect=AssertionError("mixed topology must not enable unproven channels")):
                    self.check(panel)
                raw = self.widget(panel, QPlainTextEdit, "PairDetails").toPlainText()
                self.assertIn(f'矩形保留岛 {ctx["island_ids"].index(rectangle_id)+1} ID "{rectangle_id}"', raw)
                self.assertIn(f'正交 L 保留岛 {ctx["island_ids"].index(l_id)+1} ID "{l_id}"', raw)
                self.assertIn("相离", raw)
                candidate = self.widget(panel, QLabel, "Candidate").text()
                self.assertIn("一个矩形岛、一个正交 L 岛", candidate)
                self.assertIn("仍需另行复核工艺", candidate)
                dialog = self.enter(panel, entry)
                expected = [f'矩形外框 ID "{ctx["pocket_id"]}"']
                expected += [f'{"矩形保留岛" if key == rectangle_id else "正交 L 保留岛"} {i} ID "{key}"'
                             for i,key in enumerate(ctx["island_ids"], 1)]
                self.assertEqual(self.field(dialog, QLabel, "Targets").text().splitlines(), expected)
                self.assertTrue(all(self.field(dialog, QLineEdit, key).text() == "" for key in single._VALUES))
                self.assertFalse(self.field(dialog, QCheckBox, "TrialSource").isChecked())
                scope = self.field(dialog, QLabel, "Scope").text()
                self.assertIn("可能留余料", scope)
                self.assertIn("进给和转速未知", scope)
                self.clear_checks(dialog)
                self.click(dialog, "Inspect")
                self.assertIn("缺少", self.status(dialog))
                self.clear_checks(dialog)

                origin = (anchor[0]+1.375, anchor[1]-2.25)
                recipe = self.recipe(rim, origin)
                current = self.configure(ctx, recipe)
                actual_summary, actual_motions = self.mcp_steps(current)
                self.assertEqual(actual_summary["region_hash"], review["region_hash"])
                rows = defaultdict(lambda: defaultdict(list))
                for step in actual_motions:
                    if step["motion"] == "cut":
                        rows[step["path_ref"][0]][step["start_mm"][1]].append(step)

                with patch.object(self.c, "_engraving_region_toolpath_snapshot",
                                  wraps=self.c._engraving_region_toolpath_snapshot) as capture:
                    self.prepare(dialog, recipe)
                    capture.assert_not_called()
                    self.click(dialog, "Preview")
                    capture.assert_called_once_with(**current)
                    self.assertIn(actual_summary["model_hash"], self.status(dialog))
                    self.assertIn("有切线进入原 L 岛凹角", self.status(dialog))
                    layers = self.field(dialog, QComboBox, "Layer")
                    cuts = self.field(dialog, QComboBox, "CutRow")
                    self.assertEqual(layers.count(), 3)
                    for layer in (0,2,1):
                        layers.setCurrentIndex(layer)
                        self.assertEqual(cuts.currentIndex(), 0)
                        observed = self.overlay()
                        self.assertEqual(observed, self.painter_paths(
                            [a for spans in rows[layer].values() for a in spans], origin))
                        i, (y, spans) = next((i, item) for i,item in enumerate(rows[layer].items()) if len(item[1]) == 3)
                        self.assertIn("3 段", cuts.itemText(i+1))
                        cuts.setCurrentIndex(i+1)
                        self.assertEqual(self.overlay(), self.painter_paths(spans, origin))
                        self.assertIn(f"工件 Y {y}", self.field(dialog, QLabel, "CutRowDetail").text())
                        self.assertIn("段与段之间不是切削", self.field(dialog, QLabel, "CutRowDetail").text())
                        self.assertTrue(all(len(item)==2 for item in self.overlay()))
                    capture.assert_called_once()
                self.assertEqual(self.window.canvas.transform(), view)
                self.assertFalse(self.window.canvas._cam_paths)
                self.assertEqual(self.state(), before)
                dialog.close()
                self.assertEqual(self.overlay(), ())

    def test_wrong_shapes_or_packet_late_replies_tight_corridor_and_aba_never_paint(self):
        ctx, _, _, (rim,*_) = self.fixture(lambda x,y:(x,y), (0,0),rectangle=(39.25,40.,54.,54.))
        panel, second, entry = self.selectors(ctx["pocket_id"], ctx["island_ids"])
        self.check(panel)
        self.assertTrue(entry.isVisible())
        second.setEditText(ctx["island_ids"][0])
        self.assertFalse(entry.isVisible())
        self.assertFalse(self.widget(panel, QPushButton, "Check").isEnabled())
        second.setEditText(ctx["island_ids"][1])
        self.assertFalse(entry.isVisible())
        self.check(panel)
        dialog = self.enter(panel, entry)

        recipe = self.recipe(rim, (0,0))
        before = self.state()
        self.prepare(dialog, recipe)
        self.click(dialog, "Preview")
        self.assertIn("通道", self.status(dialog))
        self.clear_checks(dialog)

        smaller = self.recipe(rim,(0,0),diameter=3.5)
        self.prepare(dialog, smaller)
        self.click(dialog, "Preview")
        self.assertGreater(len(self.overlay()), 0)
        self.field(dialog, QComboBox, "CutRow").setCurrentIndex(1)
        exact = self.c._engraving_region_toolpath_snapshot

        def swapped_result(**kwargs):
            op, report = exact(**kwargs)
            return op, report | {"rectangular_island_id": report["orthogonal_l_island_id"]}

        def mutated_model(**kwargs):
            op, report = exact(**kwargs)
            last = op.steps[-1]
            return replace(op, steps=(*op.steps[:-1], replace(last, end=(*last.end[:2], last.end[2]+1)))), report

        for fault in (swapped_result, mutated_model):
            with patch.object(self.c,"_engraving_region_toolpath_snapshot",side_effect=fault):
                self.click(dialog, "Preview")
            self.assertIn("未生成刀路", self.status(dialog))
            self.clear_checks(dialog)
            self.prepare(dialog, smaller)

        def step_aba(**kwargs):
            result = exact(**kwargs)
            diameter = self.field(dialog, QLineEdit, "Diameter")
            old = diameter.text()
            diameter.setText("3.625")
            diameter.setText(old)
            return result

        with patch.object(self.c,"_engraving_region_toolpath_snapshot",side_effect=step_aba):
            self.click(dialog, "Preview")
        self.clear_checks(dialog)
        self.prepare(dialog, smaller)
        self.click(dialog, "Preview")
        self.assertGreater(len(self.overlay()), 0)
        self.window.showMinimized()
        self.app.processEvents()
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.clear_checks(dialog)
        self.assertEqual(self.state(), before)

        self.prepare(dialog, smaller)
        self.click(dialog, "Preview")
        self.assertGreater(len(self.overlay()), 0)
        self.c.update_layer("Shape four", frozen=True, **self.c.guard())
        self.clear_checks(dialog)
        self.c.undo(**self.c.guard())
        self.clear_checks(dialog)
        self.assertEqual(self.state()[-1], before[-1])

        panel2, _, entry2 = self.selectors(ctx["pocket_id"], ctx["island_ids"])
        self.check(panel2)
        dialog2 = self.enter(panel2, entry2)
        self.prepare(dialog2, smaller)
        self.click(dialog2, "Preview")
        self.assertGreater(len(self.overlay()), 0)
        self.action("二维刀路预览…").trigger()
        self.clear_checks(dialog2)

    def test_no_mixed_recipe_for_original_open_bulged_or_touching_islands(self):
        for opts in ({"rectangle": (35.,40.,47.,54.)}, {"native_closed": False}, {"bulge": True}):
            with self.subTest(opts=opts):
                ctx, _, _, _ = self.fixture(lambda x,y:(x,y), (0,0), **opts)
                before = self.state()
                panel, _, entry = self.selectors(ctx["pocket_id"], ctx["island_ids"])
                self.check(panel)
                self.assertTrue(entry.isHidden())
                self.assertFalse(self.widget(panel, QPushButton, "OpenChannels").isVisible())
                self.assertEqual(self.overlay(), ())
                self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
