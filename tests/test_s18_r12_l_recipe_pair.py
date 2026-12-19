"""Public R12 inputs reach explicitly reviewed, independent S17 and S18 previews."""

import asyncio
from copy import deepcopy
from fractions import Fraction as F
from itertools import pairwise
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_recipe_pair as baseline
import test_engraving_recipe_pair_desktop as desktop
from test_engraving_intent import mark
from test_s18_orthogonal_l_island_recipe import distance_sq

_L_MODE = "orthogonal_l_island_pocket"
_PAIR, _ENG = "preview_engraving_recipe_pair", "inspect_engraving_recipe_pair_eng_requirements"


def synthetic_input(path, *, base=(64.125, -32.5), mirror=False, narrow=False):
    ox, oy = base
    sx = -1 if mirror else 1

    def position(x, y):
        return ox + sx*x, oy + y

    drawing = ezdxf.new("R12")
    roles = ("Outer", "Keepout", "Bend", "Stroke", "Reference")
    for i, name in enumerate(roles, start=2):
        drawing.layers.new(name, dxfattribs={"color": i})
    drawing.layers.get("Reference").lock()
    m = drawing.modelspace()
    rim = tuple(position(*p) for p in ((0, 0), (54, 0), (54, 44), (0, 44)))
    cut_x = 35.5 if narrow else 25.75
    island = tuple(position(*p) for p in ((11.125, 10), (37, 10), (37, 20.375),
                                          (cut_x, 20.375), (cut_x, 35.25), (11.125, 35.25)))
    m.add_polyline2d(island[::-1] if mirror else island, close=True, dxfattribs={"layer": "Keepout"})
    center = position(-22.125, 17)
    m.add_arc(center, 2.25, 345, 25, dxfattribs={"layer": "Bend"})
    m.add_polyline2d([(*position(-29, 7), -1), (*position(-21, 7), 0)], format="xyb",
                     dxfattribs={"layer": "Stroke"})
    m.add_line(position(-28, 28), position(-19, 29), dxfattribs={"layer": "Stroke"})
    m.add_polyline2d(rim, close=True, dxfattribs={"layer": "Outer"})
    m.add_circle(position(46, 35), 1, dxfattribs={"layer": "Reference"})
    drawing.saveas(path)
    return dict(rim=rim, island=island, center=center, region_origin=position(2.375, -3.125),
                stroke_origin=position(-24.25, 11.875))


def declared(guard, inventory, geometry, *, reverse=False, run):
    # The layer names are synthetic human identification cues. No production
    # operation derives roles from these labels or imports an automatic selection.
    def source(name):
        return [row["id"] for row in inventory if row["layer"] == name]

    perimeter, = source("Outer")
    island, = source("Keepout")
    tracing = source("Bend") + source("Stroke")
    assignments = [mark(perimeter, "pocket"), mark(island, "island"), *(mark(e, "on_line") for e in tracing)]
    intent = run("preview_engraving_intent", dict(assignments=assignments, **guard))
    common = dict(assignments=assignments, draft_hash=intent["draft_hash"], **guard)
    region_keys = dict(pocket_id=perimeter, island_ids=[island])
    checked = run("inspect_engraving_region", common | region_keys)
    region_keys["region_hash"] = checked["region_hash"]

    def process(mode, identity, origin, stock_box, diameter, depth, safety):
        keys = ("mode", "tool", "stock", "frame", "depth_mm", "max_stepdown_mm", "safety_z_mm",
                "compensation" if mode == "on_line" else "stepover_mm")
        return dict(mode=mode, units="mm", depth_mm=depth, max_stepdown_mm=.75, safety_z_mm=safety,
                    tool=dict(tool_id=identity+"-tool", kind="flat_end", diameter_mm=diameter),
                    stock=dict(stock_id=identity+"-stock", bounds_work_mm=stock_box, thickness_mm=5.875),
                    frame=dict(frame_id=identity+"-frame", origin_drawing_xy_mm=list(origin),
                               xy_axes="drawing_xy_aligned", z_zero="stock_top"),
                    sources=dict.fromkeys(keys, "offline_trial_value"))

    origin = geometry["region_origin"]
    xx, yy = zip(*geometry["rim"])
    box = [min(xx)-origin[0]-1, min(yy)-origin[1]-1, max(xx)-origin[0]+1, max(yy)-origin[1]+1]
    pocket = process(_L_MODE, "r12-region", origin, box, 4., 1.875, 4.25) | {"stepover_mm": 2.75}
    stroke = process("on_line", "r12-trace", geometry["stroke_origin"], [-19, -19, 21, 24],
                     1.5, 1.25, 3.375) | {"entity_ids": tracing, "compensation": "none"}
    line_review = run("inspect_engraving_recipe", common | {"recipe": stroke})
    pocket_review = run("inspect_engraving_region_recipe", common | region_keys | {"recipe": pocket})
    plans = [dict(kind="on_line", recipe=stroke, recipe_hash=line_review["recipe_hash"]),
             dict(kind=_L_MODE, pocket_id=perimeter, island_id=island, region_hash=checked["region_hash"],
                  recipe=pocket, recipe_hash=pocket_review["recipe_hash"])]
    return common | {"operations": plans[::-1] if reverse else plans}, checked, tracing


class S18R12LRecipePairTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.workspace / "public-import.dxf"
        self.server = make_server(self.workspace)

    state = baseline.EngravingRecipePairTests.state
    refuse = baseline.EngravingRecipePairTests.refuse
    individual = baseline.EngravingRecipePairTests.individual

    def tool(self, name, arguments, *, error=False):
        def dispatch(workspace, tool, args):
            data = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), data)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                result = await self.server.call_tool(name, arguments)
                return result.structured_content["error" if error else "result"]

        return asyncio.run(call())

    def imported(self, geometry, *, reverse=False):
        settings = {"path": self.path.name, "preserve_layer_state": True}
        no_units = self.tool("preflight_dxf", settings)
        self.assertEqual(no_units["units"]["error"]["code"], "UNIT_REQUIRED")
        settings["source_unit"] = "mm"
        inspect = self.tool("preflight_dxf", settings)
        self.assertEqual((inspect["modelspace_count"], inspect["accepted_count"]), (6, 6))
        self.assertTrue(inspect["ready_to_import"])
        old = self.c.guard()
        self.assertEqual(self.tool("import_dxf", settings | old)["entity_count"], 6)
        guard = self.c.guard()
        self.assertNotEqual(guard["document_id"], old["document_id"])
        source, = self.c.document.drawing.sources
        self.assertEqual((source.kind, source.source_unit, source.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        rows = self.tool("list_entities", guard)["entities"]
        self.assertEqual({row["layer"] for row in rows}, {"Outer", "Keepout", "Bend", "Stroke", "Reference"})
        self.c.select_entities([next(row["id"] for row in rows if row["layer"] == "Reference")])
        return declared(guard, rows, geometry, reverse=reverse, run=self.tool)

    def test_real_import_digests_exact_ops_true_arcs_and_real_recess_through_registered_tools(self):
        for base, mirror in (((64.125, -32.5), False), ((-643_591.875, 571_630.125), True)):
            with self.subTest(base=base, mirror=mirror):
                geo = synthetic_input(self.path, base=base, mirror=mirror)
                source_bytes = self.path.read_bytes()
                request, region, trace = self.imported(geo, reverse=mirror)
                self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", _L_MODE))
                before = self.state()
                with patch("engraving.storage.read_dxf", side_effect=AssertionError("no read of the source after import")):
                    baseline_pair = self.c.preview_engraving_recipe_pair(**request, limit=100)
                    first = self.tool(_PAIR, request | {"limit": 100})
                    self.assertEqual(first, baseline_pair)
                    self.assertFalse(first["machine_ready"] or first["supports_save"] or first["supports_export"])
                    self.assertFalse(first["inter_operation_motions_generated"])
                    self.assertEqual(first["same_declared_context"], {"stock": False, "tool": False, "frame": False})
                    batch = first["batch_hash"]
                    seen = []
                    for index, row in enumerate(first["operations"]):
                        operation = request["operations"][index]
                        page = self.tool(_PAIR, request | {"operation_index": index, "batch_hash": batch, "limit": 100})["page"]
                        oracle = self.individual(request, index, limit=100)
                        self.assertEqual({k:v for k, v in row.items() if k not in {"kind", "operation_index"}},
                                         {k:v for k, v in oracle.items() if k not in {"steps", "next_offset", "offset", "operation_index"}})
                        steps = []
                        while True:
                            self.assertEqual(page["steps"], oracle["steps"])
                            self.assertEqual(page["model_hash"], row["model_hash"])
                            steps.extend(page["steps"])
                            next_offset = page["next_offset"]
                            if next_offset is None:
                                break
                            page = self.tool(_PAIR, request | {"operation_index": index, "batch_hash": batch,
                                                              "offset": next_offset, "limit": 100})["page"]
                            oracle = self.individual(request, index, model_hash=row["model_hash"], offset=next_offset, limit=100)
                        self.assertEqual(len(steps), row["step_count"])
                        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(steps)))
                        self.assertTrue(all(a["start_mm"][2] == a["end_mm"][2] == row["parameters"]["safety_z_mm"]
                                            for a in steps if a["motion"] == "connect"))
                        seen.append(steps)
                        if row["kind"] == "on_line":
                            self.assertEqual(row["entity_ids"], trace)
                            arcs = [item for item in steps if item["type"] == "arc"]
                            self.assertEqual({item["sweep_deg"] for item in arcs}, {-180, 40})
                            ox, oy = geo["stroke_origin"]
                            short = next(item for item in arcs if item["sweep_deg"] == 40)
                            self.assertEqual((short["radius_mm"], short["center_mm"][:2]),
                                             (2.25, [geo["center"][0]-ox, geo["center"][1]-oy]))
                            self.assertIn(short["entity_id"], trace)
                        else:
                            self.assertEqual(row["entity_ids"], [operation["pocket_id"], operation["island_id"]])
                            self.assertTrue(row["concavity_scan_verified"])
                            self.assertFalse(row["coverage_verified"])
                            self.verify_recess(steps, geo, mirror)

                    eng = self.tool(_ENG, request | {"batch_hash": batch})
                    self.assertEqual(eng, self.c.inspect_engraving_recipe_pair_eng_requirements(**request, batch_hash=batch))
                    self.assertEqual(eng["status"], "blocked")
                    self.assertFalse(eng["can_write_eng"] or eng["writes_files"] or eng["inter_operation_motions_generated"])
                    for row, original, steps in zip(eng["operations"], first["operations"], seen, strict=True):
                        self.assertEqual((row["kind"], row["source_hash"], row["step_count"]),
                                         (original["kind"], original["model_hash"], len(steps)))
                        self.assertFalse(row["eligible_eng_source"])
                self.assertEqual(self.path.read_bytes(), source_bytes)
                self.assertEqual(self.state(), before)

    def verify_recess(self, steps, geo, mirrored):
        ox, oy = geo["region_origin"]
        pts = tuple(tuple(map(F, p)) for p in geo["island"])
        a, b = sorted((pts[2][0], pts[3][0]))
        lower, upper = pts[3][1], pts[4][1]
        witness = set()
        for item in steps:
            self.assertEqual(item["type"], "line")
            if item["motion"] != "cut":
                continue
            p, q = item["start_mm"], item["end_mm"]
            left, right = sorted((F(p[0]+ox), F(q[0]+ox)))
            y = F(p[1]+oy)
            self.assertEqual(y, F(q[1]+oy))
            for start, end in zip(pts, pts[1:] + pts[:1], strict=True):
                self.assertGreater(distance_sq(left, right, y, start, end), 4)
            if lower < y < upper and max(left, a) < min(right, b):
                self.assertTrue(left < a if mirrored else right > b)
                witness.add(item["path_ref"][0])
        self.assertEqual(witness, {0, 1, 2})

    def test_new_shape_strict_failure_late_proof_and_expired_pair_no_partial_reply(self):
        geo = synthetic_input(self.path, narrow=True)
        request, _, _ = self.imported(geo)
        before = self.state()
        self.assertIn("第 2 道", self.refuse("POCKET_ISLAND_CLEARANCE", request, limit=1))
        denied = self.tool(_PAIR, request | {"limit": 1}, error=True)
        self.assertEqual(denied["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertEqual(self.state(), before)
        geo = synthetic_input(self.path)
        request, _, _ = self.imported(geo)
        before = self.state()
        batch = self.tool(_PAIR, request | {"limit": 1})["batch_hash"]
        self.assertEqual(self.tool(_PAIR, request | {"operations": request["operations"][::-1],
                                                   "batch_hash": batch, "limit": 1}, error=True)["code"], "PREVIEW_MISMATCH")

        for replace in ("list", "extra", "different_mode"):
            bad = deepcopy(request)
            row = bad["operations"][1]
            if replace == "list":
                row["island_ids"] = [row.pop("island_id")]
            elif replace == "extra":
                row["island_ids"] = [row["island_id"]]
            else:
                row["kind"] = "convex_linear_island_pocket"
            self.refuse("INVALID_ARGUMENT", bad, limit=1)
            with self.assertRaises(ToolError):
                self.tool(_PAIR, bad)
        shifted = deepcopy(request)
        shifted["operations"][1]["recipe"]["mode"] = "rectangular_island_pocket"
        self.refuse("INVALID_ENGRAVING_RECIPE", shifted)
        actual = self.c._engraving_region_toolpath_snapshot

        def lacks_witness(*args, **kwargs):
            op, report = actual(*args, **kwargs)
            return op, {**report, "concavity_scan_verified": False}

        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=lacks_witness):
            failed = self.tool(_PAIR, request | {"limit": 1}, error=True)
            self.assertEqual(failed["code"], "INVALID_TOOLPATH")
            self.assertIn("第 2 道", failed["message"])
            self.assertEqual(self.tool(_ENG, request | {"batch_hash": batch}, error=True)["code"], "INVALID_TOOLPATH")
        with self.assertRaises(ToolError):
            self.tool(_ENG, request | {"batch_hash": batch, "destination": "unrequested.txt"})
        self.assertEqual(self.state(), before)
        island = request["operations"][1]["island_id"]
        self.c.move_entities([island], (.125, 0), **self.c.guard())
        self.assertEqual(self.tool(_PAIR, request | {"batch_hash": batch}, error=True)["code"], "STALE_DOCUMENT")
        self.assertFalse(self.c.document.drawing.cam_operations)


class S18R12LRecipePairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    input = desktop.EngravingRecipePairDesktopTests.input
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    check_then_compute = desktop.EngravingRecipePairDesktopTests.check_then_compute

    def test_actual_desktop_review_and_eng_blocker_for_imported_l_remain_read_only(self):
        path = self.workspace / "other-r12.dxf"
        geo = synthetic_input(path, base=(-713_083.75, 494_716.125), mirror=True)
        self.c.import_dxf(path, source_unit="mm", preserve_layer_state=True, **self.c.guard())
        guard = self.c.guard()
        request, _, _ = declared(guard, self.c.list_entities(**guard)["entities"], geo, reverse=True,
                                  run=lambda name, args: getattr(self.c, name)(**args))
        before = self.state()
        self.open()
        first = self.read_mcp(request, limit=desktop.PAGE_SIZE)
        batch = first["batch_hash"]
        other = self.read_mcp(request, batch_hash=batch, operation_index=1, limit=desktop.PAGE_SIZE)
        blockers = self.read_mcp(request, tool=_ENG, batch_hash=batch)
        with patch.object(self.c, "_engraving_recipe_pair_snapshot",
                          wraps=self.c._engraving_recipe_pair_snapshot) as compute:
            self.check_then_compute(request)
            self.assertEqual(self.read_rows(), first["page"]["steps"])
            self.assertIn("正交 L 岛清料", self.w_Operation.currentText())
            self.assertIn("有离线切线进入原凹角", self.w_OperationInfo.text())
            self.assertIn("不代表完整覆盖", self.w_OperationInfo.text())
            self.w_Operation.setCurrentIndex(1)
            self.assertEqual(self.read_rows(), other["page"]["steps"])
            self.assertIn("沿线", self.w_Operation.currentText())
            self.assertNotIn("原凹角", self.w_OperationInfo.text())
            self.assertTrue(any(row.get("sweep_deg") == 40 for row in self.read_rows()))
            compute.assert_called_once_with(**request)
            self.w_EngInspect.click()
            self.assertEqual(self.w_Tabs.currentIndex(), 2)
            self.assertIn(blockers["diagnostic_hash"], self.w_EngReport.toPlainText())
            self.assertIn("第 1 道 · 正交 L 岛清料", self.w_EngReport.toPlainText())
            self.assertIn("来源不可用于写出", self.w_EngReport.toPlainText())
            self.assertIn("写出仍受阻", self.w_EngStatus.text())
            self.assertEqual(compute.call_count, 2)  # Explicit new diagnostic, not step page.
        text = self.w_Input.toPlainText()
        self.w_Input.setPlainText(text + " ")
        self.w_Input.setPlainText(text)
        self.assertFalse(self.w_Tabs.isTabEnabled(1) or self.w_Tabs.isTabEnabled(2))
        self.assertEqual(self.w_EngReport.toPlainText(), "")
        self.assertEqual(self.state(), before)
