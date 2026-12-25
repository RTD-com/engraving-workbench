"""Registered and desktop workflows exercising a real imported R12 dual-island pair."""
from collections import Counter
from copy import deepcopy
from fractions import Fraction as F
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import storage
import test_engraving_recipe_pair_desktop as desktop
from test_engraving_intent import mark
import test_s18_r12_l_perimeter_pair as single
import test_s18_r12_l_recipe_pair as registered

_MODE = "orthogonal_l_perimeter_two_rectangular_islands_pocket"
_PAIR = "preview_engraving_recipe_pair"
_PREPARE = "prepare_engraving_recipe_pair"
_ENG = "inspect_engraving_recipe_pair_eng_requirements"
_CAPTURE = "capture_engraving_recipe_pair_preset"
_REBIND = "rebind_engraving_recipe_pair_preset"


def authored_r12(path, anchor, *, mirror=False, narrow=False):
    sx = -1 if mirror else 1

    def pos(x, y):
        return anchor[0]+sx*x, anchor[1]+y

    drawing = ezdxf.new("R12")
    for layer in ("Rim", "Keep", "Retain", "Arc", "Bulge", "Line", "Guide"):
        drawing.layers.new(layer)
    drawing.layers.get("Guide").lock()
    model = drawing.modelspace()
    x, y, w, h = 34.625, 32.75, 92.125, 69.25
    rim = tuple(pos(*t) for t in ((0, 0), (w, 0), (w, y), (x, y), (x, h), (0, h)))
    boxes = ((8.875, 11.375, 22.625, 24.25), (26.625 if narrow else 52.125, 13.125, 76.375, 26.75))
    for i, (a, b, c, d) in enumerate(boxes):
        island = tuple(pos(*t) for t in ((a, b), (c, b), (c, d), (a, d)))
        model.add_polyline2d(island[::-1] if i == 1 else island, close=True,
                             dxfattribs={"layer": ("Keep", "Retain")[i]})
    center = pos(-23.625, 16.25)
    model.add_arc(center, 3.375, 352, 27, dxfattribs={"layer": "Arc"})
    model.add_polyline2d([(*pos(-31, 7), -1), (*pos(-21, 7), 0)], format="xyb", dxfattribs={"layer": "Bulge"})
    line = pos(-32.125, 27), pos(-21.375, 30.25)
    model.add_line(*line, dxfattribs={"layer": "Line"})
    model.add_polyline2d(rim[::-1] if mirror else rim, close=True, dxfattribs={"layer": "Rim"})
    model.add_circle(pos(72, 47), 1.125, dxfattribs={"layer": "Guide"})
    drawing.saveas(path)
    return {"rim": rim, "arc_center": center, "line": line, "trace_origin": pos(-24.125, 13.25),
            "region_origin": pos(4.125, -2.375), "notch": (pos(x, y), pos(w, h)),
            "arms": ((pos(0, y), pos(x, h)), (pos(x, 0), pos(w, y)))}


def declaration(c, geometry, *, region_first=False):
    draft, ids = single.draft(c, geometry)
    stroke, region = draft["operations"]
    region["kind"] = region["recipe"]["mode"] = _MODE
    region["island_ids"] = [ids["Retain"], region.pop("island_id")]  # deliberately different from import order
    draft["assignments"].insert(2, mark(ids["Retain"], "island"))
    draft["operations"] = [region, stroke] if region_first else [stroke, region]
    return draft, ids


class S18R12LPerimeterTwoPairTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = registered.S18R12LRecipePairTests.state
    paged = single.S18R12LPerimeterPairTests.paged

    def imported(self, anchor=(13.125, -46.375), *, mirror=False, narrow=False):
        geometry = authored_r12(self.path, anchor, mirror=mirror, narrow=narrow)
        preflight = self.tool("preflight_dxf", {"path": self.path.name})
        self.assertEqual(preflight["units"]["error"]["code"], "UNIT_REQUIRED")
        result = self.tool("import_dxf", {"path": self.path.name, "source_unit": "mm",
                                         "preserve_layer_state": True, **self.c.guard()})
        self.assertEqual(result["entity_count"], 7)
        source, = self.c.document.drawing.sources
        self.assertEqual((source.kind, source.source_unit, source.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        request, ids = declaration(self.c, geometry, region_first=mirror)
        return request, ids, geometry

    def test_actual_r12_mcp_pair_preserves_both_original_islands_true_arcs_and_frames(self):
        for anchor, mirror in (((13.125, -46.375), False), ((618_154.75, -431_924.625), True)):
            with self.subTest(anchor=anchor, mirror=mirror):
                request, ids, geometry = self.imported(anchor, mirror=mirror)
                self.c.select_entities([ids["Guide"]])
                before = self.state()
                with (patch.object(storage, "read_dxf", side_effect=AssertionError("no reread after explicit import")),
                      patch.object(self.c, "_engraving_recipe_pair_snapshot") as work):
                    prepared = self.tool(_PREPARE, request)
                    work.assert_not_called()
                self.assertEqual(prepared["status"], "ready_for_preview")
                handoff = prepared["handoff"]
                self.assertEqual(handoff, self.c.prepare_engraving_recipe_pair(**request)["handoff"])
                index = 0 if mirror else 1
                region, trace = handoff["operations"][index], handoff["operations"][1-index]
                self.assertEqual((region["kind"], trace["kind"]), (_MODE, "on_line"))
                ordered = [ids["Retain"], ids["Keep"]]
                self.assertEqual(region["island_ids"], ordered)
                preview = self.tool(_PAIR, handoff | {"limit": 6})
                self.assertEqual(preview, self.c.preview_engraving_recipe_pair(**handoff, limit=6))
                self.assertEqual(preview["same_declared_context"], dict(stock=False, frame=False, tool=False))
                for flag in ("machine_ready", "supports_save", "supports_export", "inter_operation_motions_generated"):
                    self.assertIs(preview[flag], False)

                stroke_info, region_info = preview["operations"][1-index], preview["operations"][index]
                self.assertEqual(stroke_info["frame"]["origin_drawing_xy_mm"], list(geometry["trace_origin"]))
                self.assertEqual(region_info["frame"]["origin_drawing_xy_mm"], list(geometry["region_origin"]))
                self.assertEqual(region_info["entity_ids"], [ids["Rim"], *ordered])
                self.assertEqual(region_info["two_sided_island_scan_verified_ids"], ordered)
                self.assertTrue(region_info["both_outer_arms_scanned"] and region_info["residual_material_possible"])
                self.assertFalse(region_info["coverage_verified"])
                stroke = self.paged(handoff, preview, 1-index)
                cuts = [step for step in stroke if step["motion"] == "cut"]
                self.assertEqual({r["sweep_deg"] for r in cuts if r["type"] == "arc"}, {35., -180.})
                ccw = next(r for r in cuts if r["entity_id"] == ids["Arc"])
                self.assertEqual(ccw["center_mm"][:2], [x-t for x, t in zip(
                    geometry["arc_center"], geometry["trace_origin"], strict=True)])
                line = next(r for r in cuts if r["entity_id"] == ids["Line"])
                self.assertEqual([line["start_mm"][:2], line["end_mm"][:2]],
                                 [[x-t for x, t in zip(p, geometry["trace_origin"], strict=True)] for p in geometry["line"]])
                clearing = self.paged(handoff, preview, index)
                self.assertTrue(any(step["motion"] == "connect" for step in clearing))
                rows, arms = Counter(), set()
                for r in clearing:
                    if r["motion"] != "cut":
                        continue
                    self.assertEqual((r["entity_id"], r["type"]), (ids["Rim"], "line"))
                    a, b = (tuple(F(x+t) for x, t in zip(r[key][:2], geometry["region_origin"], strict=True))
                            for key in ("start_mm", "end_mm"))
                    level = r["path_ref"][0]
                    self.assertEqual(a[1], b[1])
                    rows[level, a[1]] += 1
                    self.assertFalse(single.enters(a, b, geometry["notch"]))
                    arms.update((level, k) for k, arm in enumerate(geometry["arms"]) if single.enters(a, b, arm))
                self.assertEqual({level for (level, _), count in rows.items() if count == 3}, {0, 1, 2})
                self.assertEqual(arms, {(level, arm) for level in range(3) for arm in range(2)})
                diagnostic = self.tool(_ENG, handoff | {"batch_hash": preview["batch_hash"]})
                self.assertEqual(diagnostic["status"], "blocked")
                self.assertEqual(diagnostic["action_count"], preview["step_count"])
                for flag in ("can_write_eng", "writes_files", "machine_ready", "inter_operation_motions_generated"):
                    self.assertIs(diagnostic[flag], False)
                self.assertEqual(self.state(), before)

    def test_exact_identifiers_preset_and_late_bad_clearing_never_return_first_trace_page(self):
        request, ids, _ = self.imported()
        c = self.c
        handoff = self.tool(_PREPARE, request)["handoff"]
        first = self.tool(_PAIR, handoff | {"limit": 1})
        before = self.state()
        preset = self.tool(_CAPTURE, {"handoff": handoff, **c.guard()})
        self.assertEqual(preset["preset"]["operations"][1]["island_ids"], [ids["Retain"], ids["Keep"]])
        bad = deepcopy(handoff)
        bad["operations"][1]["island_id"] = bad["operations"][1]["island_ids"][0]
        with self.assertRaises(ToolError):
            self.tool(_PAIR, bad)
        bad["operations"][1].pop("island_id")
        bad["operations"][1]["island_ids"] = [ids["Keep"]]
        with self.assertRaises(ToolError):
            self.tool(_PAIR, bad)
        bad["operations"][1]["island_ids"] *= 2
        self.assertEqual(self.tool(_PAIR, bad, error=True)["code"], "INVALID_ARGUMENT")

        reversed_handoff = deepcopy(handoff)
        reversed_handoff["operations"][1]["island_ids"].reverse()
        error = self.tool(_PAIR, reversed_handoff, error=True)
        self.assertEqual(error["code"], "STALE_ENGRAVING_REGION")
        self.assertIn("第 2 道", error["message"])
        swapped_declaration = deepcopy(request)
        swapped_declaration["operations"][1]["island_ids"].reverse()
        swapped = self.tool(_PREPARE, swapped_declaration)["handoff"]
        self.assertEqual(self.tool(_PAIR, swapped | {"batch_hash": first["batch_hash"]}, error=True)
                         ["code"], "PREVIEW_MISMATCH")
        self.assertEqual(self.tool(_PAIR, swapped)["operations"][1]["two_sided_island_scan_verified_ids"],
                         [ids["Keep"], ids["Retain"]])

        actual = c._engraving_region_toolpath_snapshot
        for changes, code in (({"two_sided_island_scan_verified_ids": [ids["Keep"], ids["Retain"]]}, "INVALID_TOOLPATH"),
                              ({"two_sided_island_scan_verified_ids": [ids["Retain"]]}, "INVALID_TOOLPATH"),
                              ({"both_outer_arms_scanned": False}, "INVALID_TOOLPATH"),
                              ({"model_hash": "a"*64}, "PREVIEW_MISMATCH")):
            with self.subTest(changes=changes):
                def wrong(*args, **kwargs):
                    op, report = actual(*args, **kwargs)
                    return op, report | changes

                with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=wrong):
                    for route, kwargs in ((_PAIR, {"operation_index": 0, "limit": 1}),
                                          (_ENG, {"batch_hash": first["batch_hash"]})):
                        error = self.tool(route, handoff | kwargs, error=True)
                        self.assertEqual(error["code"], code)
                        self.assertIn("第 2 道", error["message"])
                        self.assertNotIn("page", error)
        self.assertEqual(self.state(), before)
        guard = c.guard()
        self.tool("save_project_as", {"path": "explicit-pair-drawing.cad.json", **guard})
        self.tool("open_project", {"path": "explicit-pair-drawing.cad.json", **guard})
        latest = self.tool(_REBIND, {"preset_json": preset["preset_json"], **c.guard()})["handoff"]
        self.assertEqual(latest["operations"][1]["island_ids"], [ids["Retain"], ids["Keep"]])
        self.assertEqual(self.tool(_PAIR, handoff, error=True)["code"], "STALE_DOCUMENT")
        self.assertTrue(self.tool(_PAIR, latest, error=False)["operations"][1]["both_outer_arms_scanned"])
        c.move_entities([ids["Retain"]], (.125, 0), **c.guard())
        self.assertEqual(self.tool(_REBIND, {"preset_json": preset["preset_json"], **c.guard()}, error=True)
                         ["code"], "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH")

        c.undo(**c.guard())  # Explicitly leave the reopened drawing clean before the next import.
        request, _, _ = self.imported(narrow=True)
        prepared = self.tool(_PREPARE, request)
        before = self.state()
        self.assertEqual(prepared["status"], "ready_for_preview")
        error = self.tool(_PAIR, prepared["handoff"] | {"limit": 1}, error=True)
        self.assertEqual(error["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertIn("第 2 道", error["message"])
        self.assertEqual(self.state(), before)


class S18R12LPerimeterTwoPairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows

    def test_existing_desktop_uses_exact_rebound_r12_handoff_and_no_recalculation_to_switch_operations(self):
        c = self.c
        source = self.workspace / "desktop-authored-pair.dxf"
        geometry = authored_r12(source, (573_014.25, -628_432.625), mirror=True)
        c.import_dxf(source, **c.guard(), source_unit="mm", preserve_layer_state=True)
        request, ids = declaration(c, geometry, region_first=True)
        ready = self.read_mcp(request, tool=_PREPARE)
        preset = self.read_mcp({"handoff": ready["handoff"], **c.guard()}, tool=_CAPTURE)
        current = self.read_mcp({"preset_json": preset["preset_json"], **c.guard()}, tool=_REBIND)
        first = self.read_mcp(current["handoff"], limit=desktop.PAGE_SIZE)
        trace = self.read_mcp(current["handoff"], operation_index=1, batch_hash=first["batch_hash"], limit=desktop.PAGE_SIZE)
        before = self.state()
        self.open()
        with patch.object(c, "_engraving_recipe_pair_snapshot", wraps=c._engraving_recipe_pair_snapshot) as frozen:
            self.w_Input.setPlainText(current["handoff_json"])
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            frozen.assert_not_called()
            self.w_Calculate.click()
            self.assertIn("正交 L 外框与双矩形岛清料", self.w_Summary.toPlainText())
            self.assertIn("两个原矩形岛各自两侧", self.w_OperationInfo.text())
            self.assertIn("不代表完整覆盖", self.w_OperationInfo.text())
            self.assertLess(self.w_OperationInfo.text().index(ids["Retain"]), self.w_OperationInfo.text().index(ids["Keep"]))
            self.assertEqual(self.read_rows(), first["page"]["steps"])
            self.w_Operation.setCurrentIndex(1)
            self.assertNotIn("两条原臂", self.w_OperationInfo.text())
            self.assertEqual(self.read_rows(), trace["page"]["steps"])
            frozen.assert_called_once_with(**current["handoff"])
        self.w_EngInspect.click()
        self.assertIn("ENG 写出仍受阻", self.w_EngStatus.text())
        self.assertIn("正交 L 外框与双矩形岛清料", self.w_EngReport.toPlainText())
        self.assertEqual(self.state(), before)
