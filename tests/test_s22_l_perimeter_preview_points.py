"""Explicit offscreen and registered S22 samples of the bounded S18 L perimeter."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPlainTextEdit, QPushButton, QTableWidget, QTabWidget

from engraving import cam, planar_playback
from engraving.document import Document
import test_engraving_region_recipe as recipes
import test_s18_orthogonal_l_perimeter_desktop as desktop
import test_s22_engraving_region_preview_points as core_probe
import test_s22_engraving_region_preview_points_desktop as point_ui

_MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
_TOOL = "inspect_engraving_region_preview_points"
_PREFIX = "rectangularIslandProbe"


class S22LPerimeterPreviewPointsTests(unittest.TestCase):
    setUp = core_probe.S22EngravingRegionPreviewPointsTests.setUp
    polygon = core_probe.S22EngravingRegionPreviewPointsTests.polygon
    guard = core_probe.S22EngravingRegionPreviewPointsTests.guard
    state = core_probe.S22EngravingRegionPreviewPointsTests.state
    motions = core_probe.S22EngravingRegionPreviewPointsTests.motions
    registered = core_probe.S22EngravingRegionPreviewPointsTests.registered
    refuse = core_probe.S22EngravingRegionPreviewPointsTests.refuse

    def scene(self, base=(0., 0.), *, mirrored=False):
        ox, oy = base

        def draw(vec):
            x, y = vec
            return (ox-x if mirrored else ox+x), oy+y

        rim = list(map(draw, ((0, 0), (69, 0), (69, 26.25), (31.75, 26.25), (31.75, 54.5), (0, 54.5))))
        island = list(map(draw, ((11.625, 33.5), (23.25, 33.5), (23.25, 45.875), (11.625, 45.875))))
        rim, island = self.polygon(rim), self.polygon(island[::-1])
        context, region = self.guard(rim, [island])
        self.assertEqual(region["s18_candidate_mode"], _MODE)
        params = recipes.EngravingRegionRecipeTests.recipe(_MODE, ox, oy, diameter=4.)
        params["stock"]["bounds_work_mm"] = [-73., -3., 4., 59.] if mirrored else [-4., -3., 74., 59.]
        params.update(depth_mm=1.875, max_stepdown_mm=.75, stepover_mm=3.125, safety_z_mm=4.5)
        reviewed = self.c.inspect_engraving_region_recipe(**context, recipe=params)
        return context | {"recipe": params, "recipe_hash": reviewed["recipe_hash"]}

    def test_all_explicit_samples_follow_finite_cut_geometry_but_not_virtual_sweep(self):
        for anchor, mirrored in (((0., 0.), False), ((-614_025.375, 528_827.25), True)):
            with self.subTest(anchor=anchor, mirrored=mirrored):
                req = self.scene(anchor, mirrored=mirrored)
                first, motions = self.motions(req)
                before = self.state()
                sign = -1 if mirrored else 1
                # A known XY crossing of the original island occurs only during
                # one virtual transfer. Pick an actual work Y on that transfer.
                island_x = sign*18.
                island_y = next(m["start_mm"][1] for m in motions if m["motion"] == "connect"
                                and m["start_mm"][1] == m["end_mm"][1] and 33.5 < m["start_mm"][1] < 45.875
                                and min(m["start_mm"][0], m["end_mm"][0]) < island_x <
                                max(m["start_mm"][0], m["end_mm"][0]))
                self.assertTrue(any(row["motion"] == "connect" and core_probe.distance2([island_x, island_y], row) == 0
                                    for row in motions))
                points = [[sign*6., island_y], [sign*52.5, 10.625], [island_x, island_y], [sign*54.25, 42.125],
                          [req["recipe"]["stock"]["bounds_work_mm"][0], -3.]]
                if not mirrored:
                    first_cut = next(row for row in motions if row["motion"] == "cut")
                    side_x = first_cut["start_mm"][0]
                    tangent = float(F(side_x) - 2)
                    y = first_cut["start_mm"][1]
                    self.assertEqual(F(tangent)+2, F(side_x))
                    self.assertEqual(core_probe.distance2([tangent, y], first_cut), 4)
                    points.extend([[tangent, y], [nextafter(tangent, -inf), y]])

                request = req | {"model_hash": first["model_hash"], "points_work_xy_mm": points}
                expected = self.c.inspect_engraving_region_preview_points(**request)
                self.assertEqual(self.registered(request), {"ok": True, "result": expected})
                self.assertEqual((expected["scope"], expected["source_model_hash"]),
                                 ("offline_engraving_region_point_probe", first["model_hash"]))
                self.assertEqual(expected["verification"], first["verification"])
                self.assertEqual(expected["source"], first["source"])
                self.assertEqual(expected["frame"], first["frame"])
                self.assertEqual(expected["stock"], first["stock"])
                self.assertTrue(expected["both_outer_arms_scanned"] and expected["residual_material_possible"])
                self.assertFalse(any(expected[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertNotIn("steps", expected)
                self.assertEqual(expected["probe_hash"], cam.canonical_digest(
                    {key: val for key, val in expected.items() if key != "probe_hash"}))
                self.assertEqual(expected["point_action_checks"], len(points)*sum(
                    row["motion"] in ("approach", "cut") for row in motions))
                self.assertEqual(expected["frame_count"], 4)
                for number, frame in enumerate(expected["frames"]):
                    work = [row for row in motions[:frame["completed_action_count"]]
                            if row["motion"] in ("approach", "cut")]
                    for point, state in zip(points, frame["samples"], strict=True):
                        self.assertEqual(state["xy_mm"], point)
                        hits = [row for row in work if core_probe.distance2(point, row) <= 4]
                        if hits:
                            z = min(action["end_mm"][2] for action in hits)
                            independently = ("lowered", z, hits[0]["index"],
                                             next(a["index"] for a in hits if a["end_mm"][2] == z))
                        else:
                            independently = ("unreached", 0., None, None)
                        self.assertEqual((state["status"], state["z_mm"], state["first_contact_action_index"],
                                          state["last_lowering_action_index"]), independently)
                    statuses = [p["status"] for p in frame["samples"]]
                    self.assertTrue(all(statuses[i] == "unreached" for i in (2, 3, 4)))
                    if number:
                        self.assertEqual(statuses[:2], ["lowered", "lowered"], "both unique arms contain real lowered points")
                        if not mirrored:
                            # At the exact nominal edge there is a first contact
                            # in a negative-depth pass; a sample one float out is untouched.
                            self.assertEqual(statuses[-2:], ["lowered", "unreached"])
                self.assertEqual(self.state(), before)

    def test_stale_or_other_sources_and_bad_tail_never_produce_even_an_initial_frame(self):
        req = self.scene()
        c = self.c
        plan, report = c._engraving_region_toolpath_snapshot(**req)
        payload = req | {"model_hash": report["model_hash"], "points_work_xy_mm": [[13., 12.], [51., 42.]]}
        self.refuse("PLANAR_PROBE_OUTSIDE_STOCK", payload | {"points_work_xy_mm": [[-4.125, 0.]]})
        self.refuse("INVALID_ARGUMENT", payload | {"island_ids": [req["island_ids"][0], "not-this-island"]})
        self.refuse("INVALID_ARGUMENT", payload | {"island_ids": [req["pocket_id"]]})
        self.refuse("UNSUPPORTED_PLANAR_PROBE_RECIPE", payload | {"recipe": req["recipe"] | {"mode": "orthogonal_l_island_pocket"}})
        self.refuse("PREVIEW_MISMATCH", payload | {"model_hash": report["s14_model_hash"]})
        for change, code in (({"both_outer_arms_scanned": False}, "INVALID_PLANAR_PLAYBACK_PATH"),
                             ({"verification": "unverified"}, "INVALID_PLANAR_PLAYBACK_PATH"),
                             ({"region_hash": "a"*64}, "PREVIEW_MISMATCH"),
                             ({"entity_ids": [req["island_ids"][0], req["pocket_id"]]}, "PREVIEW_MISMATCH")):
            with self.subTest(change=change), patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(
                    plan, report | change)), patch.object(planar_playback, "probe_recipe") as probe:
                self.refuse(code, payload)
                probe.assert_not_called()

        final = plan.steps[-1]
        malformed = replace(plan, steps=(*plan.steps[:-1], replace(final, end=(*final.end[:2], 0.0))))
        with patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(malformed, report)):
            error = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", payload)
        self.assertEqual(error.location.action_index, len(plan.steps)-1)

        original = c.document
        replacement = Document(original.drawing)
        replacement.id, replacement.revision = original.id, original.revision
        actual = planar_playback.probe_recipe

        def late(source, points):
            result = actual(source, points)
            c.document = replacement
            return result

        try:
            with patch.object(planar_playback, "probe_recipe", side_effect=late):
                response = self.registered(payload)
            self.assertEqual(response["error"]["code"], "STALE_DOCUMENT")
            self.assertNotIn("result", response)
        finally:
            c.document = original

        with self.assertRaises(ToolError):
            self.registered(payload | {"output_path": "unasked.eng"})
        self.assertFalse(c.document.drawing.cam_operations)
        c.move_entities(req["island_ids"], (0, .125), **c.guard())
        self.refuse("STALE_DOCUMENT", payload)


class S22LPerimeterPreviewPointsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = desktop.S18OrthogonalLPerimeterDesktopTests.setUp
    open = desktop.S18OrthogonalLPerimeterDesktopTests.open
    action = desktop.S18OrthogonalLPerimeterDesktopTests.action
    polygon = desktop.S18OrthogonalLPerimeterDesktopTests.polygon
    fields = desktop.S18OrthogonalLPerimeterDesktopTests.fields
    ready = desktop.S18OrthogonalLPerimeterDesktopTests.ready
    check = desktop.S18OrthogonalLPerimeterDesktopTests.check
    widget = staticmethod(desktop.S18OrthogonalLPerimeterDesktopTests.widget)
    state = desktop.S18OrthogonalLPerimeterDesktopTests.state
    field = staticmethod(desktop.S18OrthogonalLPerimeterDesktopTests.field)
    click = desktop.S18OrthogonalLPerimeterDesktopTests.click
    status = desktop.S18OrthogonalLPerimeterDesktopTests.status
    fill = desktop.S18OrthogonalLPerimeterDesktopTests.fill
    overlay = desktop.S18OrthogonalLPerimeterDesktopTests.overlay
    scene = desktop.S18OrthogonalLPerimeterDesktopTests.scene
    enter = desktop.S18OrthogonalLPerimeterDesktopTests.enter
    prepare = desktop.S18OrthogonalLPerimeterDesktopTests.prepare
    registered = point_ui.S22EngravingRegionPreviewPointsDesktopTests.registered
    rows = point_ui.S22EngravingRegionPreviewPointsDesktopTests.rows

    def widgets(self, dialog):
        for suffix, kind in (("Tabs", QTabWidget), ("Toggle", QPushButton), ("Inspect", QPushButton), ("Input", QPlainTextEdit),
                             ("Table", QTableWidget), ("Frame", QComboBox), ("Status", QLabel), ("Source", QLabel)):
            widget = dialog.findChild(kind, _PREFIX + suffix)
            self.assertIsNotNone(widget, suffix)
            setattr(self, "w_" + suffix, widget)

    def test_actual_existing_tab_draws_no_samples_and_matches_every_registered_mcp_frame(self):
        anchor = desktop._FAR
        rim, island, _ = self.scene(anchor, mirrored=True)
        before = self.state()
        dialog = self.enter(rim, island)
        self.widgets(dialog)
        self.prepare(dialog, anchor)
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        with patch.object(self.c, _TOOL, wraps=getattr(self.c, _TOOL)) as compute:
            self.w_Toggle.clicked.emit()
            self.w_Inspect.clicked.emit()
            compute.assert_not_called()
            self.click(dialog, "Preview")
            shown = self.overlay()
            self.assertTrue(shown)
            QTest.mouseClick(self.w_Toggle, Qt.MouseButton.LeftButton)
            self.assertEqual(self.w_Tabs.currentIndex(), 1)
            self.assertEqual(self.w_Input.toPlainText(), "")
            self.assertFalse(self.w_Inspect.isEnabled())
            self.assertIn(f"{anchor[0]}, {anchor[1]}", self.w_Source.text())
            self.w_Input.setPlainText("67，18\n17, 46\n57, 19\n17, 18")
            QTest.keyClick(self.w_Input, Qt.Key.Key_Return)
            compute.assert_not_called()
            QTest.mouseClick(self.w_Inspect, Qt.MouseButton.LeftButton)
            compute.assert_called_once()
            request = compute.call_args.kwargs
            self.assertEqual((request["pocket_id"], request["island_ids"]), (rim, [island]))
            self.assertEqual(request["points_work_xy_mm"], [[67., 18.], [17., 46.], [57., 19.], [17., 18.]])
            self.assertIn(request["model_hash"], self.w_Source.text())
            result = self.registered(request)
            self.assertEqual(self.rows(), result["frames"][-1]["samples"])
            self.assertEqual([row["status"] for row in self.rows()], ["lowered", "lowered", "unreached", "unreached"])
            for index, frame in enumerate(result["frames"]):
                self.w_Frame.setCurrentIndex(index)
                self.assertEqual(self.rows(), frame["samples"])
            self.assertEqual(compute.call_count, 2)  # explicit click and the separately checked MCP call only
            self.assertEqual(self.overlay(), shown)
        self.assertEqual(self.state(), before)

    def test_late_hidden_or_edited_input_cannot_repopulate_and_narrow_plan_has_no_probe(self):
        anchor = desktop._NEAR
        rim, island, _ = self.scene(anchor, shape=desktop._NARROW)
        dialog = self.enter(rim, island)
        self.widgets(dialog)
        self.prepare(dialog, anchor)
        self.click(dialog, "Preview")
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.overlay())

        rim, island, _ = self.scene(anchor)
        dialog = self.enter(rim, island)
        self.widgets(dialog)
        self.prepare(dialog, anchor)
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText("50,10")
        actual = getattr(self.c, _TOOL)

        def changed(**kwargs):
            result = actual(**kwargs)
            self.w_Input.setPlainText("50,11")
            self.w_Input.setPlainText("50,10")
            return result

        with patch.object(self.c, _TOOL, side_effect=changed):
            self.w_Inspect.click()
        self.assertEqual(self.rows(), [])
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        self.w_Input.setPlainText("9000,10")
        self.w_Inspect.click()
        self.assertIn("不在声明的毛坯边界内", self.w_Status.text())
        self.assertEqual(self.rows(), [])
        self.w_Input.setPlainText("50,10")

        def hidden(**kwargs):
            result = actual(**kwargs)
            dialog.hide()
            dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c, _TOOL, side_effect=hidden):
            self.w_Inspect.click()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.overlay())
