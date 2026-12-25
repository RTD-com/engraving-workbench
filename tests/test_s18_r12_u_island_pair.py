"""Same authored R12, separate directed trace and genuine U island clearing."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import storage, toolpath_model
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_perimeter_pair as shared
import test_s18_r12_l_recipe_pair as registered

_MODE = "orthogonal_u_island_pocket"
_PAIR, _PREPARE = "preview_engraving_recipe_pair", "prepare_engraving_recipe_pair"
_ENG = "inspect_engraving_recipe_pair_eng_requirements"
_CAPTURE, _REBIND = "capture_engraving_recipe_pair_preset", "rebind_engraving_recipe_pair_preset"


def authored_r12(path, anchor, *, mirror=False, narrow=False):
    def at(x, y):
        return anchor[0]+(-x if mirror else x), anchor[1]+(-y if mirror else y)

    drawing = ezdxf.new("R12")
    for name in ("Rim", "Keep", "Arc", "Bulge", "Line", "Guide"):
        drawing.layers.new(name)
    drawing.layers.get("Guide").lock()
    model = drawing.modelspace()
    a, b, d, h = 16.25, 12.125, 56.625, 50.75
    left, right, bottom = 26.875, 30.75 if narrow else (45.125 if mirror else 43.25), 34.375 if mirror else 29.25
    rim = [at(*pt) for pt in ((0, 0), (83.75, 0), (83.75, 67.125), (0, 67.125))]
    island = [at(*pt) for pt in ((a, b), (d, b), (d, h), (right, h), (right, bottom), (left, bottom), (left, h), (a, h))]
    model.add_polyline2d(island[2:]+island[:2], close=True, dxfattribs={"layer": "Keep"})
    center = at(-23.375, 17.125)
    model.add_arc(center, 2.5, 347, 22, dxfattribs={"layer": "Arc"})
    model.add_polyline2d([(*at(-31, 9), -1), (*at(-21.25, 9), 0)], format="xyb", dxfattribs={"layer": "Bulge"})
    line = at(-29.625, 26.875), at(-20.75, 29.125)
    model.add_line(*line, dxfattribs={"layer": "Line"})
    model.add_polyline2d(rim[::-1] if mirror else rim, close=True, dxfattribs={"layer": "Rim"})
    model.add_circle(at(72.75, 46.125), 1.25, dxfattribs={"layer": "Guide"})
    drawing.saveas(path)
    return {"rim": rim, "arc_center": center, "line": line, "notch": (at(left, bottom), at(right, h)),
            "trace_origin": at(-24.25, 13.375), "region_origin": at(3.625, -2.125)}


def declaration(c, geometry, *, region_first=False):
    args, ids = shared.draft(c, geometry, reverse=region_first)
    trace = next(row for row in args["operations"] if row["kind"] == "on_line")
    trace["recipe"]["stock"]["bounds_work_mm"] = [-19., -22., 20., 25.]
    region = next(row for row in args["operations"] if row["kind"] != "on_line")
    region["kind"] = region["recipe"]["mode"] = _MODE
    return args, ids


def digest(row):
    return sha256(json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class S18R12UIslandPairTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = registered.S18R12LRecipePairTests.state
    paged = shared.S18R12LPerimeterPairTests.paged

    def imported(self, anchor=(9.375, -22.625), *, mirror=False, narrow=False):
        geo = authored_r12(self.path, anchor, mirror=mirror, narrow=narrow)
        self.assertEqual(self.tool("preflight_dxf", {"path": self.path.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        result = self.tool("import_dxf", {"path": self.path.name, "source_unit": "mm", "preserve_layer_state": True,
                                         **self.c.guard()})
        self.assertEqual(result["entity_count"], 6)
        source, = self.c.document.drawing.sources
        self.assertEqual((source.kind, source.source_unit, source.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        request, ids = declaration(self.c, geo, region_first=mirror)
        return request, ids, geo

    def test_actual_r12_mcp_two_frames_keeps_signed_arc_and_enters_original_u_channel(self):
        for anchor, mirror in (((9.375, -22.625), False), ((621_182.125, -553_471.625), True)):
            with self.subTest(anchor=anchor, mirror=mirror):
                args, ids, geo = self.imported(anchor, mirror=mirror)
                self.c.select_entities([ids["Guide"]])
                before = self.state()
                with (patch.object(storage, "read_dxf", side_effect=AssertionError("no source reread")),
                      patch.object(self.c, "_engraving_recipe_pair_snapshot") as compute):
                    prepared = self.tool(_PREPARE, args)
                    compute.assert_not_called()
                self.assertEqual(prepared["status"], "ready_for_preview")
                handoff = prepared["handoff"]
                index = 0 if mirror else 1
                self.assertEqual(handoff["operations"][index]["island_id"], ids["Keep"])
                report = self.tool(_PAIR, handoff | {"limit": 6})
                self.assertEqual(report, self.c.preview_engraving_recipe_pair(**handoff, limit=6))
                self.assertEqual(report["same_declared_context"], dict(stock=False, frame=False, tool=False))
                for key in ("supports_save", "supports_export", "machine_ready", "inter_operation_motions_generated"):
                    self.assertIs(report[key], False)
                summary, trace_summary = report["operations"][index], report["operations"][1-index]
                self.assertEqual(summary["entity_ids"], [ids["Rim"], ids["Keep"]])
                self.assertEqual(summary["frame"]["origin_drawing_xy_mm"], list(geo["region_origin"]))
                self.assertEqual(trace_summary["frame"]["origin_drawing_xy_mm"], list(geo["trace_origin"]))
                self.assertEqual((trace_summary["tool"]["diameter_mm"], summary["tool"]["diameter_mm"]), (1.5, 4.))
                self.assertTrue(summary["channel_scan_verified"] and summary["residual_material_possible"])
                self.assertFalse(summary["coverage_verified"])
                trace = self.paged(handoff, report, 1-index)
                cuts = [step for step in trace if step["motion"] == "cut"]
                self.assertEqual({step["sweep_deg"] for step in cuts if step["type"] == "arc"}, {-180., 35.})
                arc = next(step for step in cuts if step["entity_id"] == ids["Arc"])
                self.assertEqual(arc["center_mm"][:2], [x-t for x, t in zip(geo["arc_center"], geo["trace_origin"], strict=True)])
                line = next(step for step in cuts if step["entity_id"] == ids["Line"])
                self.assertEqual([line[key][:2] for key in ("start_mm", "end_mm")],
                                 [[x-t for x, t in zip(p, geo["trace_origin"], strict=True)] for p in geo["line"]])
                region = self.paged(handoff, report, index)
                self.assertTrue(any(step["motion"] == "connect" for step in region))
                layers = set()
                for step in region:
                    if step["motion"] != "cut":
                        continue
                    self.assertEqual((step["type"], step["entity_id"]), ("line", ids["Rim"]))
                    a, b = [tuple(F(x+t) for x, t in zip(step[key][:2], geo["region_origin"], strict=True))
                            for key in ("start_mm", "end_mm")]
                    if shared.enters(a, b, geo["notch"]):
                        layers.add(step["path_ref"][0])
                self.assertEqual(layers, {0, 1, 2})
                diagnostic = self.tool(_ENG, handoff | {"batch_hash": report["batch_hash"]})
                self.assertEqual(diagnostic["status"], "blocked")
                self.assertEqual(diagnostic["action_count"], report["step_count"])
                for key in ("can_write_eng", "writes_files", "machine_ready", "inter_operation_motions_generated"):
                    self.assertIs(diagnostic[key], False)
                self.assertEqual(self.state(), before)

    def test_wrong_roles_and_rebound_input_preset_require_current_exact_source(self):
        request, ids, _ = self.imported()
        old = self.tool(_PREPARE, request)["handoff"]
        before = self.state()
        bad = deepcopy(old)
        bad["operations"][1]["island_ids"] = [bad["operations"][1].pop("island_id")]
        with self.assertRaises(ToolError):
            self.tool(_PAIR, bad)
        wrong = deepcopy(old)
        wrong["operations"][1]["island_id"] = ids["Rim"]
        self.assertEqual(self.tool(_PAIR, wrong, error=True)["code"], "INVALID_ARGUMENT")
        preset = self.tool(_CAPTURE, {"handoff": old, **self.c.guard()})
        row = preset["preset"]["operations"][1]
        self.assertEqual(row["island_id"], ids["Keep"])
        self.assertEqual(row.keys(), {"kind", "recipe", "island_id", "pocket_id"})
        self.assertEqual(self.state(), before)
        guard = self.c.guard()
        self.tool("save_project_as", {"path": "公开 U 预设工程.cad.json", **guard})
        self.tool("open_project", {"path": "公开 U 预设工程.cad.json", **guard})
        rebound = self.tool(_REBIND, {"preset_json": preset["preset_json"], **self.c.guard()})
        self.assertEqual(rebound["handoff"]["operations"][1]["island_id"], ids["Keep"])
        self.assertEqual(self.tool(_PAIR, old, error=True)["code"], "STALE_DOCUMENT")
        self.assertTrue(self.tool(_PAIR, rebound["handoff"])["operations"][1]["channel_scan_verified"])
        self.c.move_entities([ids["Keep"]], (.125, 0), **self.c.guard())
        self.assertEqual(self.tool(_REBIND, {"preset_json": preset["preset_json"], **self.c.guard()}, error=True)
                         ["code"], "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH")

    def test_late_narrow_or_falsified_witness_rejects_both_preview_and_eng_diagnostic(self):
        request, ids, _ = self.imported()
        handoff = self.tool(_PREPARE, request)["handoff"]
        first = self.tool(_PAIR, handoff | {"limit": 1})
        before = self.state()
        actual = self.c._engraving_region_toolpath_snapshot

        def forged(*args):
            op, report = actual(*args)
            # Keep a genuinely continuous prefix with an exterior cut in the last layer,
            # then close that path on its genuine safe-plane retract. Other layers are intact.
            end = next(i for i, step in enumerate(op.steps) if step.motion == "retract" and step.path_ref == (2, 0))
            prefix = replace(op, steps=op.steps[:end+1])
            model = toolpath_model.Toolpath((prefix,))
            typed = toolpath_model.parse_toolpath(model.as_dict())
            self.assertEqual(typed, model)
            s14 = digest(model.as_dict())
            wrapped = digest({k: report[k] for k in ("draft_hash", "region_hash", "recipe_hash", "machine_parameters")}
                             | {"s14_model_hash": s14})
            return prefix, report | {"s14_model_hash": s14, "model_hash": wrapped, "step_count": len(prefix.steps)}

        for changes, code in (({"channel_scan_verified": False}, "INVALID_TOOLPATH"),
                              ({"island_ids": [ids["Guide"]]}, "PREVIEW_MISMATCH"),
                              ({"s14_model_hash": "0"*64}, "PREVIEW_MISMATCH"),
                              (None, "INVALID_TOOLPATH")):
            with self.subTest(changes=changes):
                def modified(*args):
                    op, report = actual(*args)
                    return op, report | changes

                with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=modified if changes else forged):
                    calls = ((_PAIR, {"operation_index": 0, "limit": 1}), (_ENG, {"batch_hash": first["batch_hash"]}))
                    for name, extra in calls:
                        error = self.tool(name, handoff | extra, error=True)
                        self.assertEqual(error["code"], code)
                        self.assertIn("第 2 道", error["message"])
                        self.assertNotIn("page", error)
                        if changes is None:
                            self.assertIn("每个返回层", error["message"])
        self.assertEqual(self.state(), before)
        request, _, _ = self.imported(narrow=True)
        prepared = self.tool(_PREPARE, request)
        self.assertEqual(prepared["status"], "ready_for_preview")
        error = self.tool(_PAIR, prepared["handoff"] | {"limit": 1}, error=True)
        self.assertEqual(error["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertIn("第 2 道", error["message"])
        self.assertNotIn("page", error)


class S18R12UIslandPairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows

    def test_original_qt_menu_rebound_u_handoff_matches_mcp_separate_actions_and_no_write(self):
        source = self.workspace / "公开桌面 U 清料.dxf"
        geo = authored_r12(source, (534_614.375, -621_271.125), mirror=True)
        c = self.c
        c.import_dxf(source, source_unit="mm", preserve_layer_state=True, **c.guard())
        request, ids = declaration(c, geo, region_first=True)
        prepared = self.read_mcp(request, tool=_PREPARE)
        preset = self.read_mcp({"handoff": prepared["handoff"], **c.guard()}, tool=_CAPTURE)
        rebound = self.read_mcp({"preset_json": preset["preset_json"], **c.guard()}, tool=_REBIND)
        handoff = rebound["handoff"]
        first = self.read_mcp(handoff, limit=desktop.PAGE_SIZE)
        trace = self.read_mcp(handoff, operation_index=1, batch_hash=first["batch_hash"], limit=desktop.PAGE_SIZE)
        before = self.state()
        self.open()
        with patch.object(c, "_engraving_recipe_pair_snapshot", wraps=c._engraving_recipe_pair_snapshot) as computed:
            self.w_Input.setPlainText(rebound["handoff_json"])
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            computed.assert_not_called()
            self.w_Calculate.click()
            self.assertIn("正交 U 岛清料", self.w_Summary.toPlainText())
            self.assertIn("各层有实际切线进入 U 岛原凹道", self.w_OperationInfo.text())
            self.assertIn("不代表完整覆盖", self.w_OperationInfo.text())
            self.assertIn(ids["Keep"], self.w_OperationInfo.text())
            self.assertEqual(self.read_rows(), first["page"]["steps"])
            self.w_Operation.setCurrentIndex(1)
            self.assertNotIn("凹道", self.w_OperationInfo.text())
            self.assertEqual(self.read_rows(), trace["page"]["steps"])
            computed.assert_called_once_with(**handoff)
        self.w_EngInspect.click()
        self.assertIn("ENG 写出仍受阻", self.w_EngStatus.text())
        self.assertIn("正交 U 岛清料", self.w_EngReport.toPlainText())
        self.assertEqual(self.state(), before)
        saved = self.w_Input.toPlainText()
        self.w_Input.setPlainText(saved + " ")
        self.w_Input.setPlainText(saved)
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(self.state(), before)
