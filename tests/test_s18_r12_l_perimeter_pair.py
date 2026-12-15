"""One native directed trace and one native L perimeter across the established pair workflow."""

from copy import deepcopy
from fractions import Fraction as F
from itertools import pairwise
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import storage
import test_engraving_recipe_pair_desktop as desktop
import test_engraving_region_recipe as recipes
from test_engraving_intent import mark
import test_s18_r12_l_recipe_pair as registered

_MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
_PAIR = "preview_engraving_recipe_pair"
_PREPARE = "prepare_engraving_recipe_pair"
_ENG = "inspect_engraving_recipe_pair_eng_requirements"
_CAPTURE = "capture_engraving_recipe_pair_preset"
_REBIND = "rebind_engraving_recipe_pair_preset"


def synthetic(path, anchor, *, mirror=False, narrow=False):
    ox, oy = anchor
    sign = -1 if mirror else 1

    def pos(x, y):
        return ox+sign*x, oy+y

    document = ezdxf.new("R12")
    for name in ("Rim", "Keep", "Arc", "Bulge", "Line", "Guide"):
        document.layers.new(name)
    document.layers.get("Guide").lock()
    model = document.modelspace()
    x, y, w, h = 30.375, 26.625, 73.25, 59.375
    rim = tuple(pos(*p) for p in ((0, 0), (w, 0), (w, y), (x, y), (x, h), (0, h)))
    a, b = 10.625, 27.125 if narrow else 22.125
    island = tuple(pos(*p) for p in ((a, 34.875), (b, 34.875), (b, 45.125), (a, 45.125)))
    model.add_polyline2d(island[::-1] if mirror else island, close=True, dxfattribs={"layer": "Keep"})
    center = pos(-24.125, 18)
    model.add_arc(center, 2.875, 341, 21, dxfattribs={"layer": "Arc"})
    model.add_polyline2d([(*pos(-31, 7), -1), (*pos(-21, 7), 0)], format="xyb", dxfattribs={"layer": "Bulge"})
    line = pos(-31.5, 30), pos(-22, 32.25)
    model.add_line(*line, dxfattribs={"layer": "Line"})
    model.add_polyline2d(rim, close=True, dxfattribs={"layer": "Rim"})
    model.add_circle(pos(56, 35), 1., dxfattribs={"layer": "Guide"})
    document.saveas(path)
    return {"rim": rim, "island": island, "arc_center": center, "line": line,
            "trace_origin": pos(-25.75, 13.375), "region_origin": pos(3.125, -2.875),
            "notch": (pos(x, y), pos(w, h)),
            "arms": ((pos(0, y), pos(x, h)), (pos(x, 0), pos(w, y)))}


def draft(c, geo, *, reverse=False):
    rows = c.list_entities(**c.guard())["entities"]
    # Test/user supplies stable IDs explicitly; these test layer names are not CAM rules.
    ids = {row["layer"]: row["id"] for row in rows}
    tracing = [ids[layer] for layer in ("Arc", "Bulge", "Line")]
    roles = [mark(ids["Rim"], "pocket"), mark(ids["Keep"], "island"), *(mark(e, "on_line") for e in tracing)]
    region_origin, trace_origin = geo["region_origin"], geo["trace_origin"]
    region = recipes.EngravingRegionRecipeTests.recipe(_MODE, *region_origin, diameter=4.)
    region.update(stepover_mm=2.875, depth_mm=1.875, max_stepdown_mm=.75, safety_z_mm=4.25)
    x, y = zip(*geo["rim"], strict=True)
    region["stock"]["bounds_work_mm"] = [min(x)-region_origin[0]-2, min(y)-region_origin[1]-2,
                                         max(x)-region_origin[0]+2, max(y)-region_origin[1]+2]
    trace = recipes.EngravingRegionRecipeTests.recipe("on_line", *trace_origin, diameter=1.5)
    del trace["stepover_mm"], trace["sources"]["stepover_mm"]
    trace["sources"]["compensation"] = "offline_trial_value"
    trace.update(entity_ids=tracing, compensation="none", safety_z_mm=3.375)
    trace["stock"] = dict(stock_id="trace-stock", bounds_work_mm=[-18., -15., 20., 25.], thickness_mm=5.625)
    trace["tool"]["tool_id"] = "trace-tool"
    trace["frame"]["frame_id"] = "trace-frame"
    operations = [dict(kind="on_line", recipe=trace),
                  dict(kind=_MODE, pocket_id=ids["Rim"], island_id=ids["Keep"], recipe=region)]
    return {"assignments": roles, "operations": operations[::-1] if reverse else operations, **c.guard()}, ids


def enters(a, b, lower_upper):
    (x0, y0), (x1, y1) = lower_upper
    lo, hi = sorted((a[0], b[0]))
    return (min(y0, y1) < a[1] < max(y0, y1)
            and max(lo, min(x0, x1)) < min(hi, max(x0, x1)))


class S18R12LPerimeterPairTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = registered.S18R12LRecipePairTests.state
    refuse = registered.S18R12LRecipePairTests.refuse

    def authored(self, anchor=(11.125, -27.375), *, mirror=False, reverse=False, narrow=False):
        source = synthetic(self.path, anchor, mirror=mirror, narrow=narrow)
        preflight = self.tool("preflight_dxf", {"path": self.path.name})
        self.assertEqual(preflight["units"]["error"]["code"], "UNIT_REQUIRED")
        result = self.tool("import_dxf", {"path": self.path.name, "source_unit": "mm",
                                         "preserve_layer_state": True, **self.c.guard()})
        self.assertEqual(result["entity_count"], 6)
        provenance, = self.c.document.drawing.sources
        self.assertEqual((provenance.kind, provenance.source_unit, provenance.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        declarations, ids = draft(self.c, source, reverse=reverse)
        return declarations, ids, source

    def paged(self, handoff, first, index):
        batch = first["batch_hash"]
        rows, offset = [], 0
        while offset is not None:
            page = self.tool(_PAIR, handoff | {"batch_hash": batch, "operation_index": index,
                                              "offset": offset, "limit": 100})["page"]
            self.assertEqual(page["model_hash"], first["operations"][index]["model_hash"])
            rows.extend(page["steps"])
            offset = page["next_offset"]
        return rows

    def test_authored_near_far_r12_independent_frames_signed_arcs_and_each_outer_arm(self):
        for anchor, mirror in (((11.125, -27.375), False), ((-538_714.625, 631_249.875), True)):
            with self.subTest(anchor=anchor, mirrored=mirror):
                declarations, ids, geom = self.authored(anchor, mirror=mirror, reverse=mirror)
                self.c.select_entities([ids["Keep"]])
                before = self.state()
                with (patch.object(storage, "read_dxf", side_effect=AssertionError("no reread after import")),
                      patch.object(self.c, "_engraving_recipe_pair_snapshot") as compute):
                    prepared = self.tool(_PREPARE, declarations)
                    compute.assert_not_called()
                self.assertEqual(prepared["status"], "ready_for_preview")
                handoff = prepared["handoff"]
                self.assertEqual(handoff, self.c.prepare_engraving_recipe_pair(**declarations)["handoff"])
                preview = self.tool(_PAIR, handoff | {"limit": 9})
                self.assertEqual(preview, self.c.preview_engraving_recipe_pair(**handoff, limit=9))
                self.assertEqual(preview["same_declared_context"], dict(stock=False, tool=False, frame=False))
                for flag in ("machine_ready", "supports_save", "supports_export", "inter_operation_motions_generated"):
                    self.assertIs(preview[flag], False)
                self.assertEqual([item["kind"] for item in preview["operations"]], [_MODE, "on_line"] if mirror
                                 else ["on_line", _MODE])
                for index, info in enumerate(preview["operations"]):
                    actions = self.paged(handoff, preview, index)
                    self.assertEqual(len(actions), info["step_count"])
                    self.assertEqual([row["index"] for row in actions], list(range(info["step_count"])))
                    self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(actions)))
                    cuts = [action for action in actions if action["motion"] == "cut"]
                    if info["kind"] == "on_line":
                        self.assertEqual(info["entity_ids"], [ids[k] for k in ("Arc", "Bulge", "Line")])
                        self.assertEqual(info["frame"]["origin_drawing_xy_mm"], list(geom["trace_origin"]))
                        self.assertEqual({row["sweep_deg"] for row in cuts if row["type"] == "arc"}, {40., -180.})
                        self.assertTrue(all(row["sweep_deg"] == -180. for row in cuts if row["entity_id"] == ids["Bulge"]))
                        for row in cuts:
                            if row["entity_id"] == ids["Arc"]:
                                self.assertEqual(row["center_mm"][:2], [x-t for x, t in zip(
                                    geom["arc_center"], geom["trace_origin"], strict=True)])
                            if row["entity_id"] == ids["Line"]:
                                self.assertEqual(row["type"], "line")
                                self.assertEqual([row["start_mm"][:2], row["end_mm"][:2]],
                                                 [[x-t for x, t in zip(p, geom["trace_origin"], strict=True)] for p in geom["line"]])
                    else:
                        self.assertEqual(info["entity_ids"], [ids["Rim"], ids["Keep"]])
                        self.assertEqual(info["frame"]["origin_drawing_xy_mm"], list(geom["region_origin"]))
                        self.assertTrue(info["both_outer_arms_scanned"] and info["residual_material_possible"])
                        self.assertFalse(info["coverage_verified"])
                        witnessed = set()
                        for row in cuts:
                            self.assertEqual((row["entity_id"], row["type"]), (ids["Rim"], "line"))
                            p, q = (tuple(F(x+t) for x, t in zip(row[key][:2], geom["region_origin"], strict=True))
                                    for key in ("start_mm", "end_mm"))
                            for arm, box in enumerate(geom["arms"]):
                                if enters(p, q, box):
                                    witnessed.add((row["start_mm"][2], arm))
                            self.assertFalse(enters(p, q, geom["notch"]))
                        self.assertEqual(witnessed, {(z, arm) for z in (-.75, -1.5, -1.875) for arm in range(2)})
                diagnostics = self.tool(_ENG, handoff | {"batch_hash": preview["batch_hash"]})
                self.assertFalse(diagnostics["can_write_eng"] or diagnostics["writes_files"] or diagnostics["machine_ready"]
                                 or diagnostics["inter_operation_motions_generated"])
                self.assertEqual(diagnostics["status"], "blocked")
                self.assertEqual(diagnostics["action_count"], preview["step_count"])
                self.assertEqual(self.state(), before)

    def test_strict_single_id_presets_stale_and_late_missing_arm_never_leak_first_page(self):
        declarations, ids, _ = self.authored()
        c = self.c
        good = self.tool(_PREPARE, declarations)["handoff"]
        initial = self.tool(_PAIR, good | {"limit": 1})
        capture = self.tool(_CAPTURE, {"handoff": good, **c.guard()})
        prior = self.state()
        invalid = deepcopy(good)
        island = invalid["operations"][1]
        island["island_ids"] = [island.pop("island_id")]
        with self.assertRaises(ToolError):
            self.tool(_PAIR, invalid)
        self.refuse("INVALID_ARGUMENT", invalid)
        different = deepcopy(declarations)
        different["operations"][1]["kind"] = "orthogonal_l_island_pocket"
        different["operations"][1]["recipe"]["mode"] = "orthogonal_l_island_pocket"
        result = self.tool(_PREPARE, different)
        self.assertIsNone(result["handoff"])
        self.assertEqual(result["operations"][1]["issues"][0]["code"], "ENGRAVING_REGION_MODE_MISMATCH")

        actual = c._engraving_region_toolpath_snapshot
        for tampered, code in (({"both_outer_arms_scanned": False}, "INVALID_TOOLPATH"),
                               ({"region_hash": "e"*64}, "PREVIEW_MISMATCH")):
            with self.subTest(tampered=tampered):
                def unsound(*args, **kwargs):
                    op, report = actual(*args, **kwargs)
                    return op, report | tampered

                with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=unsound):
                    for route, extra in ((_PAIR, {"operation_index": 0, "limit": 1}),
                                         (_ENG, {"batch_hash": initial["batch_hash"]})):
                        error = self.tool(route, good | extra, error=True)
                        self.assertEqual(error["code"], code)
                        self.assertIn("第 2 道", error["message"])
        self.assertEqual(self.state(), prior)

        old = c.guard()
        self.tool("save_project_as", {"path": "explicit-drawing.cad.json", **old})
        self.tool("open_project", {"path": "explicit-drawing.cad.json", **old})
        rebind = self.tool(_REBIND, {"preset_json": capture["preset_json"], **c.guard()})
        self.assertEqual(rebind["status"], "ready_for_preview")
        self.assertEqual(self.tool(_PAIR, good | {"limit": 1}, error=True)["code"], "STALE_DOCUMENT")
        self.assertEqual(self.tool(_PAIR, rebind["handoff"] | {"batch_hash": initial["batch_hash"]}, error=True)
                         ["code"], "PREVIEW_MISMATCH")
        self.assertTrue(self.tool(_PAIR, rebind["handoff"] | {"limit": 1})["operations"][1]["both_outer_arms_scanned"])
        c.move_entities([ids["Keep"]], (0, .125), **c.guard())
        self.assertEqual(self.tool(_REBIND, {"preset_json": capture["preset_json"], **c.guard()}, error=True)
                         ["code"], "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH")
        c.undo(**c.guard())  # leave the independently reopened project unchanged before importing the next source

        declarations, _, _ = self.authored(narrow=True)
        blocked = self.tool(_PREPARE, declarations)
        self.assertEqual(blocked["status"], "ready_for_preview")
        before = self.state()
        error = self.tool(_PAIR, blocked["handoff"] | {"limit": 1}, error=True)
        self.assertEqual(error["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertIn("第 2 道", error["message"])
        self.assertEqual(self.state(), before)


class S18R12LPerimeterPairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows

    def test_existing_pair_menu_uses_rebound_r12_declarations_without_another_editor_or_recompute(self):
        c = self.c
        source = self.workspace / "desktop-authored.dxf"
        geom = synthetic(source, (524_177.25, -625_929.125), mirror=True)
        c.import_dxf(source, document_id=c.document.id, expected_revision=c.document.revision,
                     source_unit="mm", preserve_layer_state=True)
        declarations, _ = draft(c, geom, reverse=True)
        first = self.read_mcp(declarations, tool=_PREPARE)
        saved = self.read_mcp({"handoff": first["handoff"], **c.guard()}, tool=_CAPTURE)
        current = self.read_mcp({"preset_json": saved["preset_json"], **c.guard()}, tool=_REBIND)
        first = self.read_mcp(current["handoff"], limit=desktop.PAGE_SIZE)
        trace = self.read_mcp(current["handoff"], operation_index=1, batch_hash=first["batch_hash"], limit=desktop.PAGE_SIZE)
        before = self.state()
        self.open()
        with patch.object(c, "_engraving_recipe_pair_snapshot", wraps=c._engraving_recipe_pair_snapshot) as freeze:
            self.w_Input.setPlainText(current["handoff_json"])
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            freeze.assert_not_called()
            self.w_Calculate.click()
            self.assertIn("正交 L 外框与矩形岛清料", self.w_Summary.toPlainText())
            self.assertIn("两条原臂延伸区", self.w_OperationInfo.text())
            self.assertIn("不代表完整覆盖", self.w_OperationInfo.text())
            self.assertEqual(self.read_rows(), first["page"]["steps"])
            self.w_Operation.setCurrentIndex(1)
            self.assertNotIn("两条原臂", self.w_OperationInfo.text())
            self.assertEqual(self.read_rows(), trace["page"]["steps"])
            freeze.assert_called_once_with(**current["handoff"])
        self.w_EngInspect.click()
        self.assertIn("ENG 写出仍受阻", self.w_EngStatus.text())
        self.assertIn("正交 L 外框与矩形岛清料", self.w_EngReport.toPlainText())
        self.assertEqual(self.state(), before)
