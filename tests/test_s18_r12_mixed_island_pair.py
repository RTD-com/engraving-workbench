"""Authored public R12 to explicit ordered trace and mixed-island trial; no merged motion."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from itertools import pairwise
import json
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QPushButton

from engraving import cam
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
import test_engraving_recipe_pair_desktop as desktop
import test_engraving_region_recipe as recipes
import test_s18_mixed_linear_islands_recipe as mixed
import test_s18_r12_l_recipe_pair as registered
from test_s18_rectangular_island_recipe import corners

_MODE = "mixed_rectangular_l_islands_pocket"
_PAIR = "preview_engraving_recipe_pair"
_PREPARE = "prepare_engraving_recipe_pair"


def fixture(test, *, far=False, not_same_row=False):
    guard = test.c.guard()
    ox, oy = (686247.125,-584263.375) if far else (6.125, -3.25)

    def p(x, y):
        return ox+(-x if far else x), oy+y

    drawing = ezdxf.new("R12")
    for name in ("Rim", "Rectangle", "L shape", "Curve ccw", "Curve cw", "Stroke"):
        drawing.layers.new(name)
    model = drawing.modelspace()
    rim = tuple(p(*xy) for xy in corners(mixed._RIM))
    l_island = tuple(p(*xy) for xy in mixed._L_ISLAND)
    empty = tuple(p(*xy) for xy in corners(mixed._EMPTY_CORNER))
    rectangle = tuple(p(*xy) for xy in corners((42.,2.,61.,8.) if not_same_row else mixed._RECT))
    model.add_polyline2d(l_island[::-1], close=True, dxfattribs={"layer":"L shape"})
    model.add_arc(p(-31,20), 3.25, 345., 38., dxfattribs={"layer":"Curve ccw"})
    model.add_line(p(-37,6), p(-40.,12.375), dxfattribs={"layer":"Stroke"})
    model.add_polyline2d(rim, close=True, dxfattribs={"layer":"Rim"})
    model.add_polyline2d([(*p(-35,31),-1.),(*p(-25,31),0.)], format="xyb", dxfattribs={"layer":"Curve cw"})
    model.add_polyline2d(rectangle, close=True, dxfattribs={"layer":"Rectangle"})
    path = test.workspace / "合成两道.dxf"
    drawing.saveas(path)
    # Local execution is still the real registered MCP context (strict schema).
    failed = test.tool("preflight_dxf", {"path":path.name})
    assert failed["units"]["error"]["code"] == "UNIT_REQUIRED"
    test.tool("import_dxf", {"path":path.name, "source_unit":"mm", **guard})
    c = test.c
    by_layer = {entry["layer"]:entry["id"] for entry in c.list_entities(**c.guard())["entities"]}
    rim_id,l_id,rect_id = (by_layer[key] for key in ("Rim","L shape","Rectangle"))
    trace_ids = [by_layer[key] for key in ("Curve cw","Stroke","Curve ccw")]
    islands = [l_id,rect_id] if far else [rect_id,l_id]
    marks = [mark(rim_id,"pocket"), *(mark(k,"island") for k in islands), *(mark(k,"on_line") for k in trace_ids)]
    clearing = mixed.S18MixedLinearIslandsRecipeTests.recipe(rim,p(3.25,-2.125))
    stroke = recipes.EngravingRegionRecipeTests.recipe("on_line",*p(-33.,22.5),diameter=1.125)
    stroke.pop("stepover_mm")
    stroke["sources"]["compensation"] = stroke["sources"].pop("stepover_mm")
    stroke.update(compensation="none",entity_ids=trace_ids,depth_mm=1.25, max_stepdown_mm=.625)
    stroke["stock"] = {"stock_id":"stroke-stock","bounds_work_mm":[-16,-23,18,22],"thickness_mm":4.75}
    stroke["frame"]["frame_id"] = "stroke-frame"
    stroke["tool"]["tool_id"] = "stroke-flat"
    unbound = {"assignments": marks,
               "operations":[{"kind":"on_line","recipe":stroke},
                             {"kind":_MODE,"pocket_id":rim_id,"island_ids":islands,"recipe":clearing}],
               **c.guard()}
    if far:
        unbound["operations"].reverse()
    return unbound,(rim, rectangle, l_island, empty),(l_id,rect_id)


class MixedIslandsPairTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = mixed.S18MixedLinearIslandsRecipeTests.state
    exact_ring = staticmethod(mixed.S18MixedLinearIslandsRecipeTests.exact_ring)
    verify_cut = mixed.S18MixedLinearIslandsRecipeTests.verify_cut

    def handoff(self, draft):
        with patch.object(self.c,"_engraving_region_toolpath_snapshot",side_effect=AssertionError("prepare calculated path")):
            answer = self.tool(_PREPARE,draft)
        self.assertEqual(answer["status"],"ready_for_preview")
        self.assertFalse(answer["toolpath_generated"] or answer["supports_save"] or answer["supports_export"])
        self.assertEqual(json.loads(answer["handoff_json"]), answer["handoff"])
        self.assertEqual(set(answer["handoff"]), {"assignments","draft_hash","operations","document_id","expected_revision"})
        return answer["handoff"]

    def deny(self, method, arguments, code):
        before = self.state()
        error = self.tool(method,arguments,error=True)
        self.assertEqual(error["code"],code,error)
        self.assertNotIn("page",error)
        self.assertNotIn("operations",error)
        self.assertEqual(self.state(),before)
        return error

    def individual(self, settings, index):
        row = settings["operations"][index]
        request = {k:v for k,v in settings.items() if k != "operations"}
        if row["kind"] == "on_line":
            return self.c._engraving_recipe_toolpath_snapshot(**request,recipe=row["recipe"],recipe_hash=row["recipe_hash"])
        return self.c._engraving_region_toolpath_snapshot(**request,**{k:v for k,v in row.items() if k != "kind"})

    def test_mirrored_r12_real_arcs_roles_whole_exact_models_and_per_layer_three_cut_certificates(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                draft, rings, (l_id,rect_id) = fixture(self,far=far)
                settings = self.handoff(draft)
                roles = settings["operations"]
                lane = 0 if far else 1
                selected = roles[lane]["island_ids"]
                prior = self.state()
                batch = self.tool(_PAIR, settings | {"limit": 9})
                batch_hash = batch["batch_hash"]
                identity = {key:batch[key] for key in ("scope","schema_version","document_id","revision","draft_hash")}
                models = []
                self.assertEqual(batch["operations"][lane]["entity_ids"],[roles[lane]["pocket_id"],*selected])
                self.assertEqual(batch["same_declared_context"],{"tool":False,"frame":False,"stock":False})
                self.assertFalse(batch["supports_save"] or batch["supports_export"] or batch["machine_ready"]
                                 or batch["inter_operation_motions_generated"])
                expected = []
                for i, summary in enumerate(batch["operations"]):
                    op, source = self.individual(settings,i)
                    steps = [{"index": j, **m.as_dict()} for j,m in enumerate(op.steps)]
                    expected.append(steps)
                    for key,value in source.items():
                        self.assertEqual(summary[key],value,key)
                    self.assertTrue(all(a["end_mm"]==b["start_mm"] for a,b in pairwise(steps)))
                    if i != lane:
                        sweeps = {row.get("sweep_deg") for row in steps if row.get("type")=="arc"}
                        self.assertIn(-180.,sweeps)
                        self.assertIn(53.,sweeps)
                        self.assertNotIn("mixed_island_pair_witnesses",summary)
                    else:
                        witness = summary["mixed_island_pair_witnesses"]
                        self.assertEqual((witness["orthogonal_l_island_id"],witness["rectangular_island_id"]),(l_id,rect_id))
                        self.assertEqual(witness["source_model_hash"], summary["model_hash"])
                        self.assertEqual(witness["island_ids"],selected)
                        self.assertEqual(summary["mixed_island_pair_witness_hash"], cam.canonical_digest(witness))
                        self.assertEqual([mark["depth_mm"] for mark in witness["layers"]],[-.75,-1.5,-1.875])
                        origin = summary["frame"]["origin_drawing_xy_mm"]
                        work_rings = tuple(self.exact_ring(ring,origin) for ring in rings)
                        draw_rings = tuple(self.exact_ring(ring) for ring in rings)
                        for proof in witness["layers"]:
                            middle = [steps[i] for i in proof["cut_action_indices"]]
                            self.assertEqual(len(middle),3)
                            for move in middle:
                                self.assertEqual((move["motion"],move["type"],move["entity_id"]),
                                                 ("cut","line",roles[lane]["pocket_id"]))
                                self.assertEqual(move["path_ref"][0],proof["layer_index"])
                                self.assertEqual(move["start_mm"][1:], [proof["work_y_mm"],proof["depth_mm"]])
                            spans = [sorted((m["start_mm"][0],m["end_mm"][0])) for m in middle]
                            self.assertTrue(all(a[1]<b[0] for a,b in pairwise(spans)))
                            notch = steps[proof["concavity_action_index"]]
                            self.assertEqual(notch["path_ref"][0],proof["layer_index"])
                            self.assertEqual(notch["motion"],"cut")
                            a,b = (notch[k][:2] for k in ("start_mm","end_mm"))
                            self.assertTrue(self.verify_cut(tuple(map(F,a)),tuple(map(F,b)),work_rings,F(2.125)))
                            drew = [tuple(F(x+o) for x,o in zip(p,origin,strict=True)) for p in (a,b)]
                            self.assertTrue(self.verify_cut(*drew,draw_rings,F(2.125)))
                    item = {"kind":summary["kind"],"model_hash":summary["model_hash"]}
                    if i==lane:
                        item["mixed_island_pair_witness_hash"] = summary["mixed_island_pair_witness_hash"]
                    models.append(item)
                self.assertEqual(batch_hash,cam.canonical_digest(identity | {"models":models}))
                self.assertEqual(batch["page"]["steps"],expected[0][:9])
                for i,lane_steps in enumerate(expected):
                    end = self.tool(_PAIR,settings | {"operation_index":i,"offset":len(lane_steps)-3,
                                                      "limit":3,"batch_hash":batch_hash})
                    self.assertEqual(end["page"]["steps"],lane_steps[-3:])
                    self.assertIsNone(end["page"]["next_offset"])
                self.assertEqual(self.state(),prior)
                self.deny(_PAIR,settings | {"operation_index":1},"PREVIEW_MISMATCH")
                self.deny(_PAIR,settings | {"operations":roles[::-1],"batch_hash":batch_hash},"PREVIEW_MISMATCH")
                self.assertEqual(self.tool("cam_list",{"document_id":self.c.document.id})["operations"],[])

    def test_mixed_pair_scope_boundary_wrong_order_and_late_typed_faults_return_nothing(self):
        draft,_,_ = fixture(self)
        settings = self.handoff(draft)
        before = self.state()
        full = self.tool(_PAIR,settings | {"limit":1})
        digest = full["batch_hash"]
        guard = self.c.guard()
        # None of the official preset, project or ENG tool schemas has opted in.
        for tool,args in (
            ("capture_engraving_recipe_pair_preset", {"handoff":settings,**guard}),
            ("store_project_recipe_pair_draft", {"name":"no","handoff":settings,"preset_hash":"0"*64,**guard}),
            ("confirm_project_recipe_pair_plan", {"name":"no","handoff":settings,"batch_hash":digest,"confirmed":True,**guard}),
            ("inspect_engraving_recipe_pair_eng_requirements", settings | {"batch_hash":digest}),
        ):
            with self.subTest(tool=tool), self.assertRaises(ToolError):
                self.tool(tool,args)
            with self.assertRaises(WorkbenchError) as failure:
                getattr(self.c,tool)(**args)
            self.assertEqual(failure.exception.code,"INVALID_ARGUMENT")
        self.assertEqual(self.state(),before)

        changed = deepcopy(settings)
        changed["operations"][1]["island_ids"].reverse()
        self.deny(_PAIR,changed | {"limit":1},"STALE_ENGRAVING_REGION")
        invalid = deepcopy(settings)
        invalid["operations"][1]["island_id"] = invalid["operations"][1]["island_ids"][0]
        with self.assertRaises(ToolError):
            self.tool(_PAIR,invalid)

        actual_region = self.c._engraving_region_toolpath_snapshot
        for fault in ("roles","motion"):
            def invalid_region(*args,**kwargs):
                op, report = actual_region(*args,**kwargs)
                if fault == "roles":
                    report = report | {"rectangular_island_id":report["orthogonal_l_island_id"]}
                else:
                    last = op.steps[-1]
                    op = replace(op, steps=(*op.steps[:-1],replace(last,end=last.start)))
                return op,report
            with self.subTest(fault=fault), patch.object(self.c,"_engraving_region_toolpath_snapshot",side_effect=invalid_region):
                failure = self.deny(_PAIR,settings | {"limit":1},"INVALID_TOOLPATH")
                self.assertIn("第 2 道",failure["message"])
        actual_trace = self.c._engraving_recipe_toolpath_snapshot

        def invalid_late_trace(*args,**kwargs):
            op, report = actual_trace(*args,**kwargs)
            return op, report | {"s14_model_hash":"4"*64}

        with patch.object(self.c,"_engraving_recipe_toolpath_snapshot",side_effect=invalid_late_trace):
            failure = self.deny(_PAIR,settings | {"operations":settings["operations"][::-1],"limit":1},"PREVIEW_MISMATCH")
            self.assertIn("第 2 道",failure["message"])

        good = self.c._engraving_recipe_pair_snapshot(**settings)
        fake = deepcopy(good[1])
        fake["operations"][1]["mixed_island_pair_witnesses"]["layers"][0]["concavity_action_index"] = 0
        with self.assertRaises(WorkbenchError) as failure:
            self.c._page_engraving_recipe_pair((good[0],fake),0,0,1,digest)
        self.assertEqual(failure.exception.code,"PREVIEW_MISMATCH")
        self.c.update_layer("Rectangle",locked=True,**self.c.guard())
        self.deny(_PAIR,settings | {"limit":1},"STALE_DOCUMENT")

    def test_valid_individual_islands_without_shared_source_row_are_not_a_paired_variant(self):
        draft,_,_ = fixture(self,not_same_row=True)
        settings = self.handoff(draft)
        operation, report = self.individual(settings,1)
        self.assertTrue(operation.steps)
        self.assertTrue(report["concavity_scan_verified"])
        self.deny(_PAIR,settings | {"limit":1},"INVALID_TOOLPATH")


class MixedIslandsPairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    input = desktop.EngravingRecipePairDesktopTests.input
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    tool = registered.S18R12LRecipePairTests.tool
    state = mixed.S18MixedLinearIslandsRecipeTests.state

    def test_paste_review_exact_mcp_rows_and_preview_only_controls_with_late_input_aba(self):
        self.server = make_server(self.workspace)
        draft,_,_ = fixture(self,far=True)
        settings = self.tool(_PREPARE,draft)["handoff"]
        first = self.tool(_PAIR,settings | {"limit": PAGE_SIZE})
        other = self.tool(_PAIR,settings | {"operation_index":1,"batch_hash":first["batch_hash"],"limit":PAGE_SIZE})
        before = self.state()
        self.open()
        self.assertEqual(self.w_Input.toPlainText(),"")
        self.input(settings)
        self.w_Inspect.click()
        self.assertIn("尚未计算刀路",self.w_Status.text())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.dialog.findChild(QPushButton,"engravingRecipePairCopyPreset").isEnabled())
        actual = self.c._engraving_recipe_pair_snapshot
        with patch.object(self.c,"_engraving_recipe_pair_snapshot",wraps=actual) as model:
            self.w_Calculate.click()
            self.assertEqual(self.w_Tabs.currentIndex(),1)
            self.assertEqual(self.read_rows(),first["page"]["steps"])
            self.assertIn("分隔两岛的同排三段",self.w_OperationInfo.text())
            self.assertFalse(self.w_EngInspect.isEnabled())
            self.w_Operation.setCurrentIndex(1)
            self.assertEqual(self.read_rows(),other["page"]["steps"])
            model.assert_called_once()
        self.w_Tabs.setCurrentIndex(0)

        def late(**kwargs):
            computed = actual(**kwargs)
            original = self.w_Input.toPlainText()
            self.w_Input.setPlainText("{}")
            self.w_Input.setPlainText(original)
            return computed

        with patch.object(self.c,"_engraving_recipe_pair_snapshot",side_effect=late):
            self.w_Calculate.click()
            self.assertFalse(self.w_Tabs.isTabEnabled(1))
            self.assertEqual(self.read_rows(),[])
            self.assertFalse(self.w_Calculate.isEnabled())
        self.assertEqual(self.state(),before)


if __name__ == "__main__":
    unittest.main()
