"""Independently authored reference records versus two truly archived and recalculated v19 lanes."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from math import ceil, nextafter, sqrt
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_motion, eng_reference_compare as compare, split_convex_recipe_pair_plan as plan_scope
from engraving.commands import Commands
from test_s24_eng_reference_compare import archive, pair
import test_s21_project_split_convex_recipe_pair_plan as v19

_COMPARE = "compare_eng_reference_to_split_convex_recipe_pair"
_READ = "read_split_convex_recipe_pair_eng_comparison_rows"
_PATH = "自主合成 对照/双道.ENG"
_KIND = v19._KIND
_SNAPSHOT = "_project_split_convex_recipe_pair_plan_snapshot"


class SavedSplitPairEngCompareTests(unittest.TestCase):
    setUp = v19.ProjectSplitConvexRecipePairPlanTests.setUp
    tool = v19.ProjectSplitConvexRecipePairPlanTests.tool
    identity = v19.ProjectSplitConvexRecipePairPlanTests.identity
    trial = v19.ProjectSplitConvexRecipePairPlanTests.trial
    prepare = v19.ProjectSplitConvexRecipePairPlanTests.prepare
    save = v19.ProjectSplitConvexRecipePairPlanTests.save
    reopen = v19.ProjectSplitConvexRecipePairPlanTests.reopen

    def state(self):
        doc = self.c.document
        return (doc.id, doc.revision, doc.drawing, doc.selection, doc.selection_epoch, tuple(doc._history),
                sorted((p.relative_to(self.workspace).as_posix(), p.read_bytes())
                       for p in self.workspace.rglob("*") if p.is_file() and not p.is_symlink()))

    def decline(self, code, method, request):
        before = self.state()
        error = self.tool(method, request, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"rows", "pairs", "operations", "comparison_hash"}.isdisjoint(error), error)
        self.assertEqual(self.state(), before)
        return error

    def draft(self, *, far):
        base = (-530_651.1875, 468_256.62109375) if far else (21.125, -15.625)
        sign = -1 if far else 1

        def geo(x, y):
            return (base[0] + sign*x, base[1] + y)

        p0, p1, p2 = (geo(0., 0.), geo(40., 0.), geo(8., 24.))
        vertices = (p0,p1,p2)
        src = ezdxf.new("R12")
        for name in ("three original edges", "unaltered true arcs"):
            src.layers.new(name)
        m = src.modelspace()
        original = [m.add_line(*line, dxfattribs={"layer": "three original edges"})
                    for line in ((p1,p0),(p1,p2),(p0,p2))]
        curve = m.add_polyline2d([(*geo(-56., 13.), sign), (*geo(-48., 13.), -sign), (*geo(-40., 13.), 0.)],
                                 format="xyb", dxfattribs={"layer": "unaltered true arcs"})
        file = self.workspace / "自行注明尺寸的双道图.dxf"
        src.saveas(file)
        self.assertEqual(self.tool("preflight_dxf", {"path": file.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        self.tool("import_dxf", {"path": file.name, "source_unit": "mm", **self.c.guard()})
        inventory = self.c.document.drawing.entities
        # The actual authored native order is not the closed loop direction;
        # choose the three independent objects in the order below, with flips.
        self.assertEqual([entity.layer for entity in inventory], ["three original edges"]*len(original)+[curve.dxf.layer])
        rail = [{"entity_id": entity.id, "reverse": reverse}
                for entity, reverse in zip(inventory[:3], (True, False, True), strict=True)]
        trace = inventory[-1].id
        if far:
            rail = rail[1:] + rail[:1]
        self.tool("set_contour_roles", {"assignments": [{"entity_id": trace, "role": "on_line"},
                                                       {"entity_id": rail[-1]["entity_id"], "role": "region"}],
                                        **self.c.guard()})

        def settings(kind, name, origin, bounds, diameter, depth):
            source_keys = ("mode", "stock", "tool", "frame", "depth_mm", "max_stepdown_mm", "safety_z_mm",
                           "compensation" if kind == "on_line" else "stepover_mm")
            return {"mode": kind, "units":"mm", "depth_mm":depth, "max_stepdown_mm":.75, "safety_z_mm":3.25,
                    "stock":{"stock_id":name+"-stock", "bounds_work_mm":bounds, "thickness_mm":6.75},
                    "frame":{"frame_id":name+"-work", "origin_drawing_xy_mm":list(origin),
                             "xy_axes":"drawing_xy_aligned", "z_zero":"stock_top"},
                    "tool":{"tool_id":name+"-tool", "diameter_mm":diameter, "kind":"flat_end"},
                    "sources":dict.fromkeys(source_keys, "offline_trial_value")}
        region = settings(_KIND, "rim", geo(.125,-1.375), [-50.,-10.,50.,33.], 3.5, 1.5) | {"stepover_mm":2.75}
        stroke = settings("on_line", "trace", geo(-45.,10.), [-22.,-11.,22.,20.], 2., 1.5) | {
            "compensation":"none", "entity_ids":[trace],
        }
        operations = [{"kind": "on_line", "recipe": stroke}, {"kind": _KIND, "recipe": region, "edges": rail}]
        if far:
            operations.reverse()
        declarations = {
            "operations": operations, "assignments":[{"entity_id":trace, "role":"on_line"},
                 *({"entity_id": row["entity_id"], "role":"pocket"} for row in rail)],
        }
        return declarations, trace, rail, vertices

    def comparison_case(self, *, far=False):
        declarations, trace, rail, _ = self.draft(far=far)
        save_request, temporary = self.trial(declarations, name="原两道离线复核")
        record = self.tool(v19._CONFIRM, save_request)["plan"]
        self.assertEqual(self.save("自建双道.cad.json")["schema_version"], 19)
        self.reopen("自建双道.cad.json")
        current = self.tool(v19._READ, self.identity(record) | {"limit":1})
        self.assertNotEqual(current["current_batch_hash"], temporary["batch_hash"])
        snapshot, _, _ = getattr(self.c, _SNAPSHOT)(**self.identity(record))
        plans = snapshot[0]
        sign = -1 if far else 1
        blocks, mappings = [], []
        for index, lane in enumerate(current["operations"]):
            path = plans[index]
            start = next(i for i, step in enumerate(path.steps) if step.motion == "cut")
            if lane["kind"] == _KIND:
                # Independent original triangle: y>=r, 3x-y>=sqrt(10)r,
                # 3x+4y<=120-5r. Ignore the roughly micrometre inward margin
                # for this intentionally approximate reference, not in code.
                r = 1.75
                top = (120 - (5+sqrt(10))*r) / 5
                count = ceil((top-r)/2.75)
                y = r+(top-r)/(2*count)
                a, b = sorted(sign*(x-.125) for x in ((y+sqrt(10)*r)/3, (120-5*r-4*y)/3))
                shift, z = (.625, -1.125, .25), -.75
                anchor = (a-shift[0], y+1.375-shift[1], z-shift[2])
                end = (b-shift[0], anchor[1], -(z-shift[2]))
                records = [(0x07, *end), (0x07, *end)]
                n, m, tool, distance, angle = 2, 1, 1, .000125, .125
            else:
                # Both actual arcs are native opposite bulges and share the
                # original endpoint. All reference values come from drawing.
                shift, z = (-1.625, 5., -2.5), -.75

                def x(value):
                    return sign*value - shift[0]

                anchor = (x(-11.), 3.-shift[1], z-shift[2])
                end = (x(5.), anchor[1], -anchor[2])
                clockwise, counterclockwise = 0x10, 0x11
                positive = counterclockwise if not far else clockwise
                negative = clockwise if not far else counterclockwise
                records = [(positive, x(-3.), anchor[1], x(-7.), anchor[1]),
                           (positive if far else negative, x(5.), anchor[1], x(1.), anchor[1]),
                           (0x07, *end)]
                n, m, tool, distance, angle = 3, 3, 0, 0., 0.
            blocks.append((tool, 1, 0x2E+index, anchor, tuple(records), b"w" if index else b""))
            mappings.append(pair(index, path.operation_id, path.frame.frame_id, start, shift, records=n, actions=m)
                            | {"position_tolerance_mm":distance, "angle_tolerance_deg":angle})
        # Unselected payload has no supported motion encoding.
        blocks.append((0,7,0,(0.,0.,1.),((0xB1,4.),),b"."))
        data, starts, offsets = archive(blocks)
        reference = self.workspace / _PATH
        reference.parent.mkdir(exist_ok=True)
        reference.write_bytes(data)
        request = self.identity(record) | {"review_hash":current["review_hash"], "path":_PATH,
                                           "spec":{"units":"mm","pairs":mappings}}
        return request, record, current, plans, blocks, data, starts, offsets, trace, rail

    def check_exact(self, *, far):
        request, record, current, paths, _, data, starts, locations, trace, rail = self.comparison_case(far=far)
        before = self.state()
        with (patch.object(self.c, _SNAPSHOT, wraps=getattr(self.c, _SNAPSHOT)) as solve,
              patch.object(self.c, "_eng_write_preflight", side_effect=AssertionError("not a saved CAM operation")),
              patch.object(self.c, "_ordered_offline_job", side_effect=AssertionError("not an S14 job")),
              patch.object(eng_motion,"decode_motion_block",wraps=eng_motion.decode_motion_block) as decode):
            result = self.tool(_COMPARE, request)
            solve.assert_called_once()
            self.assertEqual(decode.call_count, 2)
        self.assertEqual(result, self.c.compare_eng_reference_to_split_convex_recipe_pair(**request, workspace=self.workspace))
        self.assertEqual((result["scope"],result["source_review_scope"]), (compare.SPLIT_CONVEX_SCOPE,plan_scope.REVIEW_SCOPE))
        self.assertEqual(result["source_review_hash"], current["review_hash"])
        self.assertEqual(result["source_record_hash"], record["record_hash"])
        self.assertEqual(result["source_replay_evidence_hash"], record["replay_evidence_hash"])
        self.assertEqual(result["reference_sha256"], sha256(data).hexdigest())
        self.assertEqual((result["reference_block_count"], result["pair_count"], result["row_count"]),(3,2,5))
        self.assertEqual(result["counts"], {"match":3,"not_comparable":1,"reference_only":1} if not far else
                         {"match":2,"difference":1,"not_comparable":1,"reference_only":1})
        for flag in ("whole_file_integrity_verified", "motion_classification_verified", "physical_verified",
                     "inter_operation_motions_generated", "can_write_eng", "writes_files", "machine_ready",
                     "tool_change_verified", "inter_operation_transition_verified", "active_cam_operation", "supports_export"):
            self.assertIs(result[flag], False, flag)
        read = request | {"comparison_hash":result["comparison_hash"], "limit":2}
        rows, offset = [], 0
        while offset is not None:
            page = self.tool(_READ, read | {"offset":offset})
            self.assertEqual(page, self.c.read_split_convex_recipe_pair_eng_comparison_rows(
                **read, offset=offset, workspace=self.workspace,
            ))
            offset = page["next_offset"]
            rows.extend(page["rows"])
        for i, (mapping, scope, path) in enumerate(zip(result["pairs"],result["operations"],paths,strict=True)):
            self.assertEqual(mapping["frame"], path.frame.as_dict())
            self.assertEqual(scope["source"], path.source.as_dict())
            self.assertEqual(mapping["boundary_start"]["status"], "position_only")
            self.assertEqual(mapping["block_offset"], starts[i])
            self.assertFalse(mapping["tool"]["identity_or_tool_change_verified"])
            self.assertTrue(mapping["tool"]["checks"]["diameter_mm"]["within_tolerance"])
            selected = [row for row in rows if row["pair_index"]==i]
            for row, location in zip(selected, locations[i], strict=True):
                self.assertEqual(row["reference"]["offset"], location)
                self.assertEqual(row["motion_classification"], "not_verified")
                if row["plan"] is not None:
                    action = row["action_index"]
                    self.assertEqual(row["plan"], {"index":action, **path.steps[action].as_dict()})
            if scope["kind"] == _KIND:
                self.assertEqual(scope["source_edges"], rail)
                self.assertEqual([row["status"] for row in selected], ["match","reference_only"])
                self.assertTrue(selected[1]["reference"]["repeated_position"])
                witness = selected[0]["plan_scan_witness"]
                self.assertEqual((witness["layer_index"],witness["scan_row"]),(0,0))
                start_side,end_side = ([2],[1]) if not far else ([0],[1])
                for label, indices in (("start_edges",start_side),("end_edges",end_side)):
                    self.assertEqual(witness[label], [{"edge_index": index, **rail[index]} for index in indices])
                self.assertNotIn("plan_scan_witness", selected[1])
            else:
                self.assertEqual([row["plan"]["entity_id"] for row in selected[:2]],[trace,trace])
                self.assertEqual([row["plan"]["sweep_deg"] for row in selected[:2]],[-180.,180.] if far else [180.,-180.])
                self.assertEqual(selected[1]["checks"]["arc_direction"]["within_tolerance"],not far)
                self.assertEqual(selected[-1]["status"],"not_comparable")
                self.assertEqual(selected[-1]["checks"],{"reason":"plan_motion_is_not_a_cut"})
                self.assertTrue(selected[-1]["reference"]["repeated_position"])
                self.assertEqual(mapping["boundary_end"]["status"],"not_comparable")
        self.assertEqual(self.state(), before)

    def test_actual_near_registered_geometry_reference_and_original_scan_limits(self):
        self.check_exact(far=False)

    def test_mirror_far_swapped_lane_order_signed_difference_and_independent_coordinates(self):
        self.check_exact(far=True)

    def test_paired_reference_does_not_promote_virtual_connection_or_lose_late_name_guard(self):
        request, _, _, paths, _, data, _, _, _, _ = self.comparison_case()
        scope = deepcopy(request["spec"])
        connect = next(i for i, step in enumerate(paths[1].steps) if step.motion=="connect")
        scope["pairs"][1].update(action_start=connect, action_count=2, record_count=2)
        request = request | {"spec":scope}
        summary = self.tool(_COMPARE,request)
        actual = self.tool(_READ,request | {"comparison_hash":summary["comparison_hash"]})
        terminal = [row for row in actual["rows"] if row["pair_index"] == 1]
        self.assertEqual([row["plan"]["motion"] for row in terminal], ["connect","approach"])
        self.assertTrue(all(row["status"]=="not_comparable" and "plan_scan_witness" not in row for row in terminal))
        self.assertEqual(summary["pairs"][1]["boundary_start"]["status"],"not_comparable")
        self.assertEqual(summary["pairs"][1]["boundary_end"]["status"],"not_comparable")
        ref = self.workspace / _PATH
        alternate = self.workspace / "另一普通文件.ENG"
        alternate.write_bytes(data)
        build = compare._compare_ranges

        def replace_late(*a,**kw):
            result = build(*a,**kw)
            alternate.replace(ref)
            return result

        with patch.object(compare,"_compare_ranges",side_effect=replace_late):
            error = self.tool(_READ,request | {"comparison_hash":summary["comparison_hash"]},error=True)
        self.assertEqual(error["code"],"ENG_REFERENCE_CHANGED")
        self.assertNotIn("rows",error)
        self.assertEqual(ref.read_bytes(),data)

    def test_ranges_stale_and_bad_tail_atomically_refuse_before_or_after_open(self):
        request, record, current, paths, blocks, data, _, _, trace, rail = self.comparison_case()
        result = self.tool(_COMPARE, request)
        pages = request | {"comparison_hash":result["comparison_hash"], "limit":1}
        for key, value, code in (("work_frame_id","another-frame","ENG_COMPARE_FRAME_MISMATCH"),
                                 ("operation_id",paths[0].operation_id,"INVALID_ENG_COMPARE_RANGE"),
                                 ("action_start",len(paths[1].steps),"INVALID_ENG_COMPARE_RANGE"),
                                 ("block_index",0,"INVALID_ENG_COMPARE_SPEC"),
                                 ("alignment","reflect","INVALID_ENG_COMPARE_SPEC")):
            broken = deepcopy(request["spec"])
            broken["pairs"][-1][key] = value
            with patch.object(compare,"read_reference") as not_opened:
                self.decline(code, _READ, pages | {"spec":broken})
                not_opened.assert_not_called()
        for key in ("position_tolerance_mm", "angle_tolerance_deg"):
            broken = deepcopy(request["spec"])
            del broken["pairs"][1][key]
            self.decline("INVALID_ENG_COMPARE_SPEC", _COMPARE, request | {"spec":broken})
        missing = deepcopy(request["spec"])
        missing["pairs"].pop()
        self.decline("INVALID_ENG_COMPARE_SPEC", _COMPARE, request | {"spec":missing})
        with patch.object(compare,"read_reference") as not_opened:
            self.decline("PREVIEW_MISMATCH", _READ, pages | {"review_hash":"3"*64})
            self.decline("STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN", _COMPARE, request | {"record_hash":"4"*64})
            self.decline("STALE_DOCUMENT", _COMPARE, request | {"expected_revision":999})
            not_opened.assert_not_called()
        with self.assertRaises(ToolError):
            self.tool(_COMPARE, request | {"destination":"never-output.eng"})
        for literal in ("/outside/shape.ENG", _PATH+":excluded", _PATH+"."):
            self.decline("PATH_OUTSIDE_WORKSPACE", _COMPARE, request | {"path":literal})
        broken = deepcopy(request["spec"])
        broken["pairs"][-1]["block_index"] = 10
        with patch.object(eng_motion,"decode_motion_block") as decode:
            self.decline("INVALID_ENG_COMPARE_RANGE",_READ,pages | {"spec":broken})
            decode.assert_not_called()

        # A bad reference tail in the second selected block is not within the
        # explicit range or first page, but the whole second block must decode.
        last = blocks[1]
        bad = blocks[:1] + [(*last[:4], (*last[4], (0xB1,1.)), last[-1])] + blocks[2:]
        damaged, _, locations = archive(bad)
        reference = self.workspace / _PATH
        reference.write_bytes(damaged)
        error = self.decline("UNSUPPORTED_ENG_ENCODING",_READ,pages)
        self.assertIn(f"0x{locations[1][-1]:X}",error["message"])
        reference.write_bytes(data)
        fresh = self.tool(_COMPARE,request)
        copied = self.workspace / "替换文件.ENG"
        copied.write_bytes(data)
        copied.replace(reference)
        self.decline("PREVIEW_MISMATCH",_READ,pages | {"comparison_hash":fresh["comparison_hash"]})
        revised = deepcopy(request["spec"])
        tolerance = revised["pairs"][1]["position_tolerance_mm"]
        revised["pairs"][1]["position_tolerance_mm"] = nextafter(tolerance,1.)
        fresh = self.tool(_COMPARE,request)
        self.decline("PREVIEW_MISMATCH",_READ,pages | {"spec":revised,"comparison_hash":fresh["comparison_hash"]})

        snapshot = getattr(self.c,_SNAPSHOT)

        def bad_epilogue(*a,**kw):
            frozen, metadata, handoff = snapshot(*a,**kw)
            original, raw_summary = frozen
            last = original[1]
            bad_step = replace(last.steps[-1],entity_id=trace)
            return ((original[0],replace(last,steps=last.steps[:-1]+(bad_step,))),raw_summary),metadata,handoff

        with (patch.object(self.c,_SNAPSHOT,side_effect=bad_epilogue), patch.object(compare,"read_reference") as not_opened):
            self.decline("INVALID_TOOLPATH",_READ,pages)
            not_opened.assert_not_called()
        self.decline("UNKNOWN_OPERATION","inspect_eng_write_preflight",self.c.guard() | {"operation_ids":[record["id"]]})
        old_spec = {"units":"mm","position_tolerance_mm":0.,"angle_tolerance_deg":0.,"pairs":[
            pair(0,record["id"],paths[0].frame.frame_id,0,(0.,0.,0.)),
        ]}
        self.decline("UNKNOWN_OPERATION","compare_eng_reference",self.c.guard() | {"path":_PATH,"spec":old_spec})
        self.c.set_contour_roles([{"entity_id":rail[-1]["entity_id"],"role":"ignore"}], **self.c.guard())
        with patch.object(compare,"read_reference") as not_opened:
            self.decline("STALE_PROJECT_RECIPE_PLAN_SOURCE", _READ, pages | self.c.guard())
            not_opened.assert_not_called()
        self.assertNotEqual(self.c.document.revision,current["revision"])


if __name__ == "__main__":
    unittest.main()
