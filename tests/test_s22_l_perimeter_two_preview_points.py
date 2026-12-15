"""Exact nominal probes for the same current native dual-island L-region preview."""
from dataclasses import replace
from fractions import Fraction as F
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QLineEdit

from engraving import cam, planar_playback
import test_s18_orthogonal_l_perimeter_two as geometry
import test_s18_orthogonal_l_perimeter_two_desktop as desktop
import test_s22_engraving_region_preview_points as shared
import test_s22_engraving_region_preview_points_desktop as point_ui
import test_s22_l_perimeter_preview_points as simple

_TOOL = "inspect_engraving_region_preview_points"
_MODE = "orthogonal_l_perimeter_two_rectangular_islands_pocket"


class S22LPerimeterTwoPreviewPointsTests(unittest.TestCase):
    setUp = shared.S22EngravingRegionPreviewPointsTests.setUp
    polygon = shared.S22EngravingRegionPreviewPointsTests.polygon
    guard = shared.S22EngravingRegionPreviewPointsTests.guard
    state = shared.S22EngravingRegionPreviewPointsTests.state
    motions = shared.S22EngravingRegionPreviewPointsTests.motions
    registered = shared.S22EngravingRegionPreviewPointsTests.registered
    refuse = shared.S22EngravingRegionPreviewPointsTests.refuse
    drawn = geometry.S18OrthogonalLPerimeterTwoTests.drawn
    recipe = geometry.S18OrthogonalLPerimeterTwoTests.recipe

    def scene(self, anchor=(0., 0.), orient=(-1., 1.)):
        req, report, outlines = self.drawn(anchor, orient, reverse=orient[1] < 0)
        self.assertEqual(report["s18_candidate_mode"], _MODE)
        origin = (anchor[0]+.125, anchor[1]-.25)
        recipe = self.recipe(outlines[0], origin)
        checked = self.c.inspect_engraving_region_recipe(recipe=recipe, **req)
        return req | {"recipe": recipe, "recipe_hash": checked["recipe_hash"]}, origin

    def test_two_islands_and_missing_corner_stay_unreached_even_under_real_traverses(self):
        for anchor, orient in (((0., 0.), (-1., 1.)), ((731_572.625, -552_381.875), (-1., -1.))):
            with self.subTest(anchor=anchor, orient=orient):
                req, origin = self.scene(anchor, orient)
                first, motions = self.motions(req)
                before = self.state()

                def work(xy):
                    return [a+s*v-o for a, s, v, o in zip(anchor, orient, xy, origin, strict=True)]

                def original(xy):
                    return ((v+o-a)*s for v, o, a, s in zip(xy, origin, anchor, orient, strict=True))

                left_x, right_x = (work((x, 0.))[0] for x in (15.125, 52.875))
                x_to_find = [left_x, right_x]
                points = []
                for x in x_to_find:
                    y = next(m["start_mm"][1] for m in motions if m["motion"] == "connect"
                             and m["start_mm"][1] == m["end_mm"][1]
                             and 11.875 < tuple(original(m["start_mm"][:2]))[1] < 19.5
                             and min(m["start_mm"][0], m["end_mm"][0]) < x < max(m["start_mm"][0], m["end_mm"][0]))
                    points.append([x, y])
                self.assertEqual(points[0][1], points[1][1], "same original row crosses both retained rectangles virtually")

                # Choose a real virtual traverse whose midpoint lies within the
                # omitted rectangle, not just outside some raster segments.
                for move in motions:
                    if move["motion"] != "connect":
                        continue
                    middle = [float((F(a)+F(b))/2) for a, b in zip(move["start_mm"][:2], move["end_mm"][:2], strict=True)]
                    x, y = original(middle)
                    if 33 < x < 76 and 29 < y < 62:
                        self.assertLess(shared.distance2(middle, move), F(1, 16))
                        points.append(middle)
                        break
                self.assertEqual(len(points), 3, "the emitted safe-plane path must actually traverse the missing corner")
                self.assertTrue(all(any(row["motion"] == "connect" and shared.distance2(p, row) <= F(1, 16)
                                        for row in motions) for p in points))

                gap_xy = [work((34.5, 0))[0], points[0][1]]
                vertical_xy = work((12., 44.25))
                horizontal_xy = [work((71.25, 0.))[0], points[0][1]]
                points.extend((gap_xy, vertical_xy, horizontal_xy))
                request = req | {"model_hash": first["model_hash"], "points_work_xy_mm": points}
                actual = self.c.inspect_engraving_region_preview_points(**request)
                self.assertEqual(self.registered(request), {"ok": True, "result": actual})
                self.assertEqual(actual["two_sided_island_scan_verified_ids"], req["island_ids"])
                self.assertEqual(actual["source_model_hash"], first["model_hash"])
                self.assertEqual(actual["source"], first["source"])
                self.assertEqual(actual["frame"], first["frame"])
                self.assertTrue(actual["both_outer_arms_scanned"] and actual["residual_material_possible"])
                self.assertFalse(any(actual[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertNotIn("steps", actual)
                self.assertEqual(actual["probe_hash"], cam.canonical_digest({k: v for k, v in actual.items() if k != "probe_hash"}))
                self.assertEqual(actual["frame_count"], 4)
                for frame, depth in zip(actual["frames"], (0., -.75, -1.5, -1.875), strict=True):
                    cuts = [m for m in motions[:frame["completed_action_count"]] if m["motion"] in ("approach", "cut")]
                    for index, (xy, row) in enumerate(zip(points, frame["samples"], strict=True)):
                        hits = [m for m in cuts if shared.distance2(xy, m) <= 4]
                        wanted = ("unreached", 0., None, None)
                        if hits:
                            z = min(m["end_mm"][2] for m in hits)
                            wanted = ("lowered", z, hits[0]["index"], next(m["index"] for m in hits if m["end_mm"][2] == z))
                        self.assertEqual((row["status"], row["z_mm"], row["first_contact_action_index"],
                                          row["last_lowering_action_index"]), wanted)
                        self.assertEqual(row["z_mm"], depth if index >= 3 else 0.)
                self.assertEqual(self.state(), before)

    def test_wrong_source_order_and_bad_late_or_changed_typed_action_return_no_frame(self):
        req, _ = self.scene()
        c = self.c
        motion, report = c._engraving_region_toolpath_snapshot(**req)
        context = req | {"model_hash": report["model_hash"], "points_work_xy_mm": [[-35.125, 10.125], [-17.125, 17.75]]}
        def reject(code, args):
            self.refuse(code, args)
            response = self.registered(args)
            self.assertEqual(response["error"]["code"], code)
            self.assertNotIn("result", response)

        reject("PLANAR_PROBE_OUTSIDE_STOCK", context | {"points_work_xy_mm": [[-85., 0.]]})
        reject("INVALID_ARGUMENT", context | {"island_ids": [req["island_ids"][0]]*2})
        reject("INVALID_ARGUMENT", context | {"island_ids": req["island_ids"][:1]})
        reject("STALE_ENGRAVING_REGION", context | {"island_ids": req["island_ids"][::-1]})
        reject("PREVIEW_MISMATCH", context | {"model_hash": report["s14_model_hash"]})
        reject("UNSUPPORTED_PLANAR_PROBE_RECIPE", context | {"recipe": req["recipe"] | {"mode": "pocket_raster"}})
        for changes, code in (
            ({"both_outer_arms_scanned": False}, "INVALID_PLANAR_PLAYBACK_PATH"),
            ({"two_sided_island_scan_verified_ids": req["island_ids"][::-1]}, "INVALID_PLANAR_PLAYBACK_PATH"),
            ({"two_sided_island_scan_verified_ids": req["island_ids"][:1]}, "INVALID_PLANAR_PLAYBACK_PATH"),
            ({"island_ids": req["island_ids"][::-1]}, "PREVIEW_MISMATCH"),
            ({"region_hash": "a"*64}, "PREVIEW_MISMATCH"),
            ({"stock": report["stock"] | {"thickness_mm": 1.}}, "PREVIEW_MISMATCH"),
        ):
            with (self.subTest(changes=changes),
                  patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(motion, report | changes)),
                  patch.object(planar_playback, "probe_recipe") as probe):
                reject(code, context)
                probe.assert_not_called()
        final = motion.steps[-1]
        broken = replace(motion, steps=(*motion.steps[:-1], replace(final, end=(*final.end[:2], 0.))))
        with patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(broken, report)):
            self.assertEqual(self.refuse("INVALID_PLANAR_PLAYBACK_PATH", context).location.action_index, len(motion.steps)-1)
            wire = self.registered(context)
            self.assertNotIn("result", wire)
            self.assertIn(f"动作 {len(motion.steps)-1}", wire["error"]["message"])
        # A valid action whose closure metadata was replaced after packaging
        # would pass the old sampling geometry checks, but not the real hash.
        altered = replace(motion, steps=(*motion.steps[:-1], replace(final, path_closed=not final.path_closed)))
        with patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(altered, report)):
            reject("PREVIEW_MISMATCH", context)
        with self.assertRaises(ToolError):
            self.registered(context | {"destination": "unasked.txt"})
        c.move_entities([req["island_ids"][1]], (.125, 0.), **c.guard())
        reject("STALE_DOCUMENT", context)


class S22LPerimeterTwoPreviewPointsDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = desktop.S18OrthogonalLPerimeterTwoDesktopTests.setUp
    open = desktop.S18OrthogonalLPerimeterTwoDesktopTests.open
    action = desktop.S18OrthogonalLPerimeterTwoDesktopTests.action
    polygon = desktop.S18OrthogonalLPerimeterTwoDesktopTests.polygon
    make_circle = desktop.S18OrthogonalLPerimeterTwoDesktopTests.make_circle
    fields = desktop.S18OrthogonalLPerimeterTwoDesktopTests.fields
    check = desktop.S18OrthogonalLPerimeterTwoDesktopTests.check
    add_island = desktop.S18OrthogonalLPerimeterTwoDesktopTests.add_island
    widget = staticmethod(desktop.S18OrthogonalLPerimeterTwoDesktopTests.widget)
    state = desktop.S18OrthogonalLPerimeterTwoDesktopTests.state
    field = staticmethod(desktop.S18OrthogonalLPerimeterTwoDesktopTests.field)
    click = desktop.S18OrthogonalLPerimeterTwoDesktopTests.click
    status = desktop.S18OrthogonalLPerimeterTwoDesktopTests.status
    fill = desktop.S18OrthogonalLPerimeterTwoDesktopTests.fill
    overlay = desktop.S18OrthogonalLPerimeterTwoDesktopTests.overlay
    scene = desktop.S18OrthogonalLPerimeterTwoDesktopTests.scene
    selectors = desktop.S18OrthogonalLPerimeterTwoDesktopTests.selectors
    from_review = desktop.S18OrthogonalLPerimeterTwoDesktopTests.from_review
    enter = desktop.S18OrthogonalLPerimeterTwoDesktopTests.enter
    prepare = desktop.S18OrthogonalLPerimeterTwoDesktopTests.prepare
    args = desktop.S18OrthogonalLPerimeterTwoDesktopTests.args
    widgets = simple.S22LPerimeterPreviewPointsDesktopTests.widgets
    registered = point_ui.S22EngravingRegionPreviewPointsDesktopTests.registered
    rows = point_ui.S22EngravingRegionPreviewPointsDesktopTests.rows

    def test_actual_menu_frozen_points_layers_and_current_lifecycle(self):
        anchor = desktop._FAR
        rim, ids, _, _ = self.scene(anchor, mirrored=True)
        before = self.state()
        dialog = self.enter(rim, ids)
        self.widgets(dialog)
        self.prepare(dialog, anchor)
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        c = self.c
        probe = getattr(c, _TOOL)
        coords = [[70, 52], [30, 52], [35, 25], [51, 50], [72, 19], [15, 51]]
        raw = "\n".join(f"{x}, {y}" for x, y in coords)
        with patch.object(c, _TOOL, wraps=probe) as sampled:
            self.w_Toggle.clicked.emit()
            self.w_Inspect.clicked.emit()
            sampled.assert_not_called()
            self.click(dialog, "Preview")
            shown = self.overlay()
            self.assertTrue(shown)
            self.w_Toggle.click()
            self.assertEqual(self.w_Tabs.currentIndex(), 1)
            self.assertFalse(self.w_Input.toPlainText())
            self.assertFalse(self.w_Inspect.isEnabled())
            self.w_Input.setPlainText(raw)
            self.w_Inspect.click()
            kwargs = sampled.call_args.kwargs
            self.assertEqual(kwargs["island_ids"], ids)
            self.assertEqual(kwargs["points_work_xy_mm"], coords)
            self.assertIn(kwargs["model_hash"], self.w_Source.text())
            expectation = probe(**kwargs)
            self.assertEqual(expectation["two_sided_island_scan_verified_ids"], ids)
            for i, frame in enumerate(expectation["frames"]):
                self.w_Frame.setCurrentIndex(i)
                self.assertEqual(self.rows(), frame["samples"])
                self.assertEqual(self.overlay(), shown)
            self.assertEqual([row["status"] for row in self.rows()], ["unreached"]*3 + ["lowered"]*3)
            sampled.assert_called_once()
        self.assertEqual(self.registered(kwargs), expectation)

        def abandoned(**payload):
            sampled = probe(**payload)
            self.w_Input.setPlainText("12, 5")
            self.w_Input.setPlainText(raw)
            return sampled

        with patch.object(c, _TOOL, side_effect=abandoned):
            self.w_Inspect.click()
        self.assertEqual((self.w_Frame.count(), self.rows()), (0, []))
        self.assertEqual(self.overlay(), shown)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        dialog.hide()
        self.assertEqual((self.w_Frame.count(), self.rows(), self.overlay()), (0, [], ()))
        dialog.show()
        self.app.processEvents()
        self.assertFalse(self.w_Toggle.isEnabled())
        self.assertEqual(self.state(), before)
        self.prepare(dialog, anchor)
        self.click(dialog, "Preview")
        self.w_Toggle.click()
        self.w_Input.setPlainText(raw)
        self.w_Inspect.click()
        self.assertTrue(self.rows())
        c.move_entities([ids[0]], (0, .125), **c.guard())
        self.assertEqual((self.rows(), self.overlay()), ([], ()))
        self.assertEqual(self.state()[-1], before[-1])
