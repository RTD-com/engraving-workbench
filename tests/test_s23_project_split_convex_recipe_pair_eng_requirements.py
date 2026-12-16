"""No-output evidence diagnosis for current, reopened v19 confirmed split-rim pairs."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from math import sqrt
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_motion, eng_reference_compare, eng_write_preflight, storage
from engraving.commands import Commands
from test_s14_ordered_offline_job import independent_digest
from test_s24_eng_reference_compare import pair
import test_s24_project_split_convex_recipe_pair_eng as inputs

_DIAG = "inspect_project_split_convex_recipe_pair_eng_requirements"
_SNAPSHOT = inputs._SNAPSHOT
_ARCS = "ENG_SIGNED_XY_ARCS_UNVERIFIED"
_VIRTUAL = "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED"
_TRANSITION = "ENG_JOB_TRANSITIONS_UNVERIFIED"
_NON_ELIGIBLE = "ENG_PROJECT_SPLIT_CONVEX_REVIEW_NOT_ELIGIBLE"
_SCOPE = "offline_project_split_convex_recipe_pair_eng_requirements"


class SplitConvexPairEngRequirementsTests(unittest.TestCase):
    setUp = inputs.SavedSplitPairEngCompareTests.setUp
    state = inputs.SavedSplitPairEngCompareTests.state
    tool = inputs.SavedSplitPairEngCompareTests.tool
    draft = inputs.SavedSplitPairEngCompareTests.draft
    prepare = inputs.SavedSplitPairEngCompareTests.prepare
    trial = inputs.SavedSplitPairEngCompareTests.trial
    identity = inputs.SavedSplitPairEngCompareTests.identity
    reopen = inputs.SavedSplitPairEngCompareTests.reopen
    save = inputs.SavedSplitPairEngCompareTests.save
    decline = inputs.SavedSplitPairEngCompareTests.decline

    def review(self, *, far=False, same_context=False):
        declarations, trace, rail, _ = self.draft(far=far)
        if same_context:
            stroke = next(row["recipe"] for row in declarations["operations"] if row["kind"] == "on_line")
            region = next(row["recipe"] for row in declarations["operations"] if row["kind"] == inputs._KIND)
            # This ordinary draft adds a third, different true 90° arc. Both
            # lanes opt into an explicit common frame/stock/tool, but there is
            # still no physical evidence for transferring between them.
            x, y = stroke["frame"]["origin_drawing_xy_mm"]
            bend = self.c.create_arc((x+11, y+5), (x+8+3/sqrt(2), y+5+3/sqrt(2)),
                                     (x+8, y+8), **self.c.guard())["entity_id"]
            stroke["entity_ids"].append(bend)
            declarations["assignments"].append({"entity_id":bend,"role":"on_line"})
            for key in ("frame","tool","stock"):
                stroke[key] = deepcopy(region[key])
            for settings in (stroke,region):
                settings["stock"]["bounds_work_mm"] = [-75.,-16.,65.,44.]
        request, opening = self.trial(declarations, name="原线与清料 两道读核")
        record = self.tool(inputs.v19._CONFIRM,request)["plan"]
        self.assertEqual(self.save("两道原声明.cad.json")["schema_version"],19)
        self.reopen("两道原声明.cad.json")
        scope = self.identity(record)
        current = self.tool(inputs.v19._READ,scope | {"limit":1})
        self.assertNotEqual(current["current_batch_hash"],opening["batch_hash"])
        return scope | {"review_hash":current["review_hash"]}, record, current, trace, rail

    def actions(self, scope, index, *, page_size=83):
        result, offset = [], 0
        while offset is not None:
            page = self.tool(inputs.v19._READ, scope | {"operation_index":index, "offset":offset, "limit":page_size})["page"]
            result.extend(page["steps"])
            offset = page["next_offset"]
        return result

    def locate(self, location, action, lane):
        self.assertEqual((location["operation_index"], location["operation_id"], location["action_index"]),
                         (lane["operation_index"],lane["operation_id"],action["index"]))
        for key in ("start_mm","end_mm","path_ref","entity_id"):
            self.assertEqual(location[key],action[key])
        self.assertEqual(location["layer_index"],action["path_ref"][0])
        self.assertEqual(location["frame_id"],lane["frame"]["frame_id"])

    def check_report(self, *, far):
        scope, archive, current, _, rail = self.review(far=far)
        originals = [self.actions(scope,index) for index in range(2)]
        before = self.state()
        with (patch.object(self.c,_SNAPSHOT,wraps=getattr(self.c,_SNAPSHOT)) as computed,
              patch.object(self.c,"_eng_write_preflight",side_effect=AssertionError("No writer source.")),
              patch.object(eng_reference_compare,"read_reference",side_effect=AssertionError("No reference is read.")),
              patch.object(eng_motion,"decode_motion_block",side_effect=AssertionError("No S15.")),
              patch.object(storage,"save_project",side_effect=AssertionError("No project write."))):
            report = self.tool(_DIAG,scope)
            computed.assert_called_once()
        self.assertEqual(report, getattr(self.c,_DIAG)(**scope))
        self.assertEqual(self.state(),before)
        self.assertEqual((report["scope"],report["status"],report["units"]),(_SCOPE,"blocked","mm"))
        self.assertEqual(report["review_scope"],current["scope"])
        self.assertEqual(report["review_hash"],current["review_hash"])
        self.assertEqual(report["source"], {key:current[key] for key in report["source"]})
        self.assertEqual(report["source"]["replay_evidence_hash"],archive["replay_evidence_hash"])
        for flag in ("can_write_eng","supports_export","writes_files","machine_ready","active_cam_operation",
                     "physical_verified","executable_model","inter_operation_motions_generated","target_event_semantics_verified"):
            self.assertIs(report[flag],False,flag)
        self.assertEqual(report["diagnostic_hash"],independent_digest({k:v for k,v in report.items()
                                                                      if k!="diagnostic_hash"}))
        self.assertEqual(report["action_count"],sum(map(len,originals)))
        self.assertEqual(report["operation_count"],2)
        self.assertTrue({"preflight_hash","steps","page","comparison_hash"}.isdisjoint(report))
        self.assertEqual(report["reference_comparison"]["tool"], inputs._COMPARE)
        self.assertEqual(report["reference_comparison"]["status"],"not_performed")
        self.assertFalse(report["reference_comparison"]["can_verify_target_format"])
        self.assertFalse(report["reference_comparison"]["can_verify_motion_classification"])

        whole = {row["code"]:row for row in report["requirements"]}
        for code in ("ENG_ENVELOPE_UNVERIFIED","ENG_TOOL_TABLE_UNVERIFIED","ENG_BLOCK_LAYOUT_UNVERIFIED",
                     "ENG_COORDINATE_ENCODING_UNVERIFIED","ENG_MOTION_SEMANTICS_UNVERIFIED",
                     "ENG_FEED_AND_SPEED_UNVERIFIED","ENG_TARGET_COMPATIBILITY_UNVERIFIED"):
            self.assertIsNone(whole[code]["affected_count"])
            self.assertEqual(whole[code]["locations"],[])
        self.assertNotIn("ENG_EXPLICIT_EVENTS_UNVERIFIED",whole,"No synthetic pause/tool change.")
        self.assertEqual(whole[_TRANSITION]["affected_count"],1)
        conditions = {_ARCS: 0, _VIRTUAL: 0}
        for received, model, steps in zip(report["operations"],current["operations"],originals,strict=True):
            for key in ("operation_id","operation_index","kind","frame","tool","stock","source","step_count"):
                self.assertEqual(received[key],model[key])
            self.assertEqual(received["source_model_sha256"],model["s14_model_hash"])
            self.assertEqual(received["source_hash"],model["model_hash"])
            self.assertEqual(received["declared_geometry_parameters"],model["parameters"])
            self.assertFalse(received["eligible_eng_source"])
            self.assertTrue(received["design_preview_available"])
            self.assertEqual(received["source_blocker"]["code"],_NON_ELIGIBLE)
            self.assertEqual(received["observational_machine_parameters"],{"feed_mm_min":None,"spindle_rpm":None})
            signed = [step for step in steps if step.get("sweep_deg") is not None]
            virtual = [step for step in steps if step["motion"]=="connect"]
            cuts = [step for step in steps if step["motion"]=="cut"]
            self.assertEqual(received["action_counts"], dict(Counter(step["motion"] for step in steps)))
            self.assertEqual(received["source_action_hash"],sha256(b"".join(
                json.dumps(step,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()+b"\n"
                for step in steps)).hexdigest())
            facts = received["observed_motion"]
            self.assertEqual(facts["arc_direction_counts"],{
                "clockwise":sum(step["sweep_deg"] < 0 for step in signed),
                "counterclockwise":sum(step["sweep_deg"] > 0 for step in signed),
            })
            self.assertEqual(facts["virtual_connection_count"],len(virtual))
            self.assertEqual(facts["minimum_cut_or_drill_z_mm"],
                             min(min(step["start_mm"][2],step["end_mm"][2]) for step in cuts))
            self.locate(facts["first_cut_or_drill"],cuts[0],received)
            self.locate(facts["last_cut_or_drill"],cuts[-1],received)
            requirements = {row["code"]:row for row in received["action_requirements"]}
            for code, cases in ((_ARCS,signed),(_VIRTUAL,virtual)):
                conditions[code] += len(cases)
                if not cases:
                    self.assertNotIn(code,requirements)
                    continue
                self.assertEqual(requirements[code]["affected_count"],len(cases))
                for location,step in zip(requirements[code]["locations"],cases[:8],strict=True):
                    self.locate(location,step,received)
                    if code==_ARCS:
                        self.assertEqual(location["arc"]["sweep_deg"],step["sweep_deg"])
                        self.assertEqual(location["arc"]["center_mm"],step["center_mm"])
                    else:
                        self.assertEqual(location["virtual_safety_plane_z_mm"],step["start_mm"][2])
            self.assertEqual(received["s24_plan_geometry"],{
                "line_cut_positions":len(cuts)-len(signed), "true_xy_half_turn_cuts":len(signed), "other_true_xy_arc_cuts":0,
                "non_cut_actions_not_comparable":len(steps)-len(cuts),
            })
            if received["kind"]==inputs._KIND:
                self.assertEqual(received["source_edges"],rail)
                self.assertGreater(len(virtual),8)
                for facts_key, action in (("first_cut_or_drill",cuts[0]),("last_cut_or_drill",cuts[-1])):
                    witness = facts[facts_key]["scan_witness"]
                    layer,row = action["path_ref"]
                    self.assertEqual((witness["layer_index"],witness["scan_row"]),(layer,row))
                    authored = model["scan_rows"][row]
                    for side, indices in (("start_edges","start_edge_indices"),("end_edges","end_edge_indices")):
                        self.assertEqual(witness[side],[{"edge_index":i,**rail[i]} for i in authored[indices]])
            else:
                expected = [-180.,180.]*2 if far else [180.,-180.]*2
                self.assertEqual([step["sweep_deg"] for step in signed],expected)
        for code, count in conditions.items():
            self.assertEqual(whole[code]["affected_count"],count)
            self.assertEqual(len(whole[code]["locations"]),min(count,8))
        transition, = report["transitions"]
        self.assertEqual(transition["status"],"unresolved")
        self.assertEqual(transition["same_declared_context"],{"stock":False,"tool":False,"frame":False})
        self.locate(transition["outgoing_last_original_action"],originals[0][-1],report["operations"][0])
        self.locate(transition["incoming_first_original_action"],originals[1][0],report["operations"][1])
        self.assertNotEqual(transition["outgoing_last_original_action"]["frame_id"],
                            transition["incoming_first_original_action"]["frame_id"])
        self.assertFalse(transition["inter_operation_motion_present"] or transition["same_mechanical_setup_verified"])
        self.assertTrue({"ENG_MULTI_TOOL_MAPPING_UNVERIFIED","ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED",
                         "ENG_STOCK_TRANSITION_UNVERIFIED","ENG_MECHANICAL_SETUP_UNVERIFIED"}.issubset(
                             [row["code"] for row in transition["requirements"]]))

    def test_near_current_reopened_provenance_and_blocked_requirements(self):
        self.check_report(far=False)

    def test_mirrored_known_arc_directions_and_current_reversed_lane_reports(self):
        self.check_report(far=True)

    def test_same_declared_tool_frame_stock_do_not_verify_transition_or_a_non_half_turn(self):
        request, _, _, _, _ = self.review(same_context=True)
        report = self.tool(_DIAG,request)
        transition, = report["transitions"]
        self.assertEqual(transition["same_declared_context"],{"stock":True,"tool":True,"frame":True})
        self.assertFalse(transition["inter_operation_motion_present"])
        self.assertFalse(transition["same_mechanical_setup_verified"])
        self.assertEqual(transition["status"],"unresolved")
        self.assertIn("ENG_MECHANICAL_SETUP_UNVERIFIED",[row["code"] for row in transition["requirements"]])
        self.assertNotIn("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED",[row["code"] for row in report["requirements"]])
        facts = report["operations"][0]["s24_plan_geometry"]
        self.assertEqual(facts["other_true_xy_arc_cuts"],2)
        self.assertEqual(facts["true_xy_half_turn_cuts"],4)
        self.assertFalse(report["reference_comparison"]["can_verify_target_format"])

    def test_after_diagnosis_a_late_document_change_cannot_publish_the_old_result(self):
        scope, record, _, _, rail = self.review(far=True)
        diagnose = eng_write_preflight.describe_split_convex_recipe_pair

        def during_return(*args,**kwargs):
            report = diagnose(*args,**kwargs)
            self.c.set_contour_roles([{"entity_id":rail[-1]["entity_id"],"role":"ignore"}], **self.c.guard())
            return report

        with patch.object(eng_write_preflight,"describe_split_convex_recipe_pair",side_effect=during_return):
            refused = self.tool(_DIAG,scope,error=True)
        self.assertEqual(refused["code"],"STALE_DOCUMENT")
        self.assertTrue({"operations","requirements","diagnostic_hash","transitions"}.isdisjoint(refused))
        self.assertEqual(self.tool(inputs.v19._INSPECT,self.c.guard())["plan"],record)

    def test_bounds_invalid_late_source_and_older_routes_reject_whole_result(self):
        scope, record, current, trace, rail = self.review()
        self.decline("PREVIEW_MISMATCH",_DIAG,scope | {"review_hash":"a"*64})
        self.decline("STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN",_DIAG,scope | {"record_hash":"b"*64})
        self.decline("STALE_DOCUMENT",_DIAG,scope | {"expected_revision":99})
        for extra in ({"path":"unopened.ENG"},{"controller_verified":True},{"operation_index":0},{"offset":0}):
            with self.assertRaises(ToolError):
                self.tool(_DIAG,scope|extra)
        actual = getattr(self.c,_SNAPSHOT)

        def wrong_terminal(*a,**kw):
            frozen, metadata, handoff = actual(*a,**kw)
            paths, batch = frozen
            last = paths[1]
            return ((paths[0], replace(last, steps=last.steps[:-1]+(replace(last.steps[-1],entity_id=trace),))),
                    batch), metadata, handoff

        with patch.object(self.c,_SNAPSHOT,side_effect=wrong_terminal):
            self.decline("INVALID_TOOLPATH",_DIAG,scope)
        cap = current["operations"][0]["step_count"] + 1
        with patch.object(eng_write_preflight,"MAX_ACTIONS",cap):
            failure = self.decline("ENG_PREFLIGHT_LIMIT",_DIAG,scope)
            self.assertIn(current["operations"][1]["operation_id"],failure["message"])
        with patch.object(eng_write_preflight,"MAX_REPORT_BYTES",32):
            self.decline("ENG_PREFLIGHT_LIMIT",_DIAG,scope)
        self.decline("UNKNOWN_OPERATION","inspect_eng_write_preflight",self.c.guard() | {"operation_ids":[record["id"]]})
        old = {"units":"mm","position_tolerance_mm":0.,"angle_tolerance_deg":0.,"pairs":[
            pair(0,record["id"],current["operations"][0]["frame"]["frame_id"],0,(0.,0.,0.)),
        ]}
        with patch.object(eng_reference_compare,"read_reference") as no_read:
            # The legacy flat entry validates the ordinary saved source after
            # opening its reference. It still cannot accept the v19 record.
            with patch.object(eng_reference_compare,"build",side_effect=AssertionError("Not an S23 source.")):
                self.decline("UNKNOWN_OPERATION","compare_eng_reference",self.c.guard() | {"path":"unused.ENG","spec":old})
            self.decline("STALE_PROJECT_RECIPE_PLAN","inspect_ordered_offline_job_eng_requirements",scope | {
                "planar_operation_id":"different-saved-id","source_order":["saved_planar","reviewed_pair"],
            })
            no_read.assert_called_once()
        _, metadata, handoff = actual(**self.identity(record))
        with self.assertRaises(ToolError):
            self.tool("inspect_engraving_recipe_pair_eng_requirements",handoff | {"batch_hash":metadata["current_batch_hash"]})
        with patch.object(eng_reference_compare,"read_reference") as no_read:
            self.decline("PREVIEW_MISMATCH",inputs._COMPARE,scope | {"path":"unused.ENG",
                  "review_hash":self.tool(_DIAG,scope)["diagnostic_hash"],"spec":{"units":"mm","pairs":[
                      pair(i,row["operation_id"],row["frame"]["frame_id"],1,(0.,0.,0.))
                      | {"position_tolerance_mm":0.,"angle_tolerance_deg":0.}
                      for i,row in enumerate(current["operations"])]}})
            no_read.assert_not_called()
        self.c.set_contour_roles([{"entity_id":rail[-1]["entity_id"],"role":"ignore"}], **self.c.guard())
        self.decline("STALE_PROJECT_RECIPE_PLAN_SOURCE",_DIAG,scope | self.c.guard())


if __name__ == "__main__":
    unittest.main()
