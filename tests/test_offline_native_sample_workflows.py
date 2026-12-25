"""Cross-module offline acceptance guards using only existing public synthetic geometry."""

from base64 import b64decode
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import chain
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving import eng_reference_compare
from engraving.height_grid import DESIGN_Z, SOURCE_Z
from test_s07_jdp_sections import framed
from test_s08_height_grid import grid_payload
from test_s20_relief_process import grid_at, specification
from test_s22_relief_playback import event_depth
import test_s22_l_relief_playback as registered
import test_s22_split_convex_recipe_pair_points as planar_points
import test_s24_project_split_convex_recipe_pair_eng as planar_reference


_PAIR_POINT_TOOL = "inspect_project_split_convex_recipe_pair_plan_points"
_PAIR_REQUIREMENTS_TOOL = "inspect_project_split_convex_recipe_pair_eng_requirements"
_RELIEF_POINT_TOOL = "inspect_relief_playback_explicit_points"
_RELIEF_FRAME_TOOL = "read_relief_playback_explicit_points_frame"
_WRITE_REQUIREMENTS_TOOL = "inspect_eng_write_preflight"


class OfflineR12NativeWorkflowTests(unittest.TestCase):
    reference = planar_reference.SavedSplitPairEngCompareTests
    setUp, tool, state = reference.setUp, reference.tool, reference.state
    draft, comparison_case = reference.draft, reference.comparison_case
    prepare, identity, trial = reference.prepare, reference.identity, reference.trial
    save, reopen = reference.save, reference.reopen

    def assert_refused(self, tool, args, code):
        before = self.state()
        response = self.tool(tool, args, error=True)
        self.assertEqual(response["code"], code, response)
        self.assertTrue({"lanes", "rows", "operations", "page", "diagnostic_hash", "probe_hash"}.isdisjoint(response))
        self.assertEqual(self.state(), before)

    def check_reopened_workflow(self, far):
        mapping, record, review, _, _, reference_bytes, _, offsets, trace, rim = self.comparison_case(far=far)
        project = self.workspace / "自建双道.cad.json"
        original = next(self.workspace.glob("*.dxf"))
        original.unlink()  # Neither archived recomputation nor comparison may import again.
        state = self.state()
        saved = json.loads(project.read_bytes())
        self.assertEqual((saved["schema_version"], saved["cam_operations"]), (19, []))
        self.assertEqual(saved["split_convex_recipe_pair_plan"], record)
        self.assertNotIn('"steps"', json.dumps(record))
        scope = self.identity(record) | {"review_hash": review["review_hash"]}
        self.assertFalse({"path", "spec"}.intersection(scope))
        lanes = review["operations"]
        self.assertEqual([lane["operation_index"] for lane in lanes], [0, 1])
        self.assertNotEqual(lanes[0]["frame"], lanes[1]["frame"])
        self.assertNotEqual(lanes[0]["tool"], lanes[1]["tool"])

        report = self.tool(planar_reference._COMPARE, mapping)
        page = self.tool(planar_reference._READ, mapping | {"comparison_hash": report["comparison_hash"], "limit": 100})
        self.assertEqual(report["source_review_hash"], review["review_hash"])
        self.assertEqual(report["reference_sha256"], sha256(reference_bytes).hexdigest())
        self.assertEqual([r["reference"]["offset"] for r in page["rows"]], list(chain.from_iterable(offsets[:2])))
        self.assertFalse(report["can_write_eng"] or report["motion_classification_verified"] or report["whole_file_integrity_verified"])
        expected_counts = {"match": 2 if far else 3, "reference_only": 1, "not_comparable": 1}
        if far:
            expected_counts["difference"] = 1
        self.assertEqual(report["counts"], expected_counts)
        if far:
            difference, = [row for row in page["rows"] if row["status"] == "difference"]
            self.assertFalse(difference["checks"]["arc_direction"]["within_tolerance"])

        lane_inputs = []
        for lane in lanes:
            hits = [row["plan"] for row in page["rows"] if row["pair_index"] == lane["operation_index"]
                    and row["plan"] is not None and row["plan"]["motion"] == "cut"]
            if lane["kind"] == "on_line":
                self.assertEqual([s["sweep_deg"] for s in hits], [-180., 180.] if far else [180., -180.])
                self.assertEqual({s["entity_id"] for s in hits}, {trace})
                points = [planar_points._arc_midpoint(s) for s in hits] + [planar_points._interpolate(hits[-1])]
            else:
                self.assertEqual(lane["source_edges"], rim)
                self.assertEqual(len(hits), 1)
                middle = planar_points._interpolate(hits[0])
                points = [middle, [middle[0], -8.]]
            lane_inputs.append({k: lane[k] for k in planar_points._LANE_KEYS} | {"points_work_xy_mm": points})
        point_request = scope | {"lanes": lane_inputs}
        probe = self.tool(_PAIR_POINT_TOOL, point_request)
        self.assertEqual(probe["source_review_hash"], report["source_review_hash"])
        self.assertEqual((probe["plan_id"], probe["record_hash"]), (record["id"], record["record_hash"]))
        self.assertFalse(probe["inter_operation_motions_generated"] or probe["coverage_verified"])
        for lane, expected in zip(probe["lanes"], lane_inputs, strict=True):
            lane_index = lane["operation_index"]
            cuts = [row for row in page["rows"] if row["pair_index"] == lane_index
                    and row["plan"] is not None and row["plan"]["motion"] == "cut"]
            end = lane["frames"][-1]["samples"]
            self.assertEqual([point["xy_mm"] for point in end], expected["points_work_xy_mm"])
            self.assertEqual([point["status"] for point in end], ["lowered"] * len(cuts) + ["unreached"])
            for row, point in zip(cuts, end[:-1], strict=True):
                self.assertEqual(point["first_contact_action_index"], row["action_index"])
                action = next(move for move in lane["cut_actions"] if move["index"] == row["action_index"])
                self.assertEqual({k: action[k] for k in row["plan"]}, row["plan"])
                if lane["kind"] != "on_line":
                    self.assertEqual(action["scan_witness"], row["plan_scan_witness"])
            self.assertEqual(end[-1]["z_mm"], 0.)

        with patch.object(eng_reference_compare, "read_reference", side_effect=AssertionError("S23 does not read S24 data")):
            diagnosis = self.tool(_PAIR_REQUIREMENTS_TOOL, scope)
        self.assertEqual((diagnosis["review_hash"], diagnosis["status"]), (report["source_review_hash"], "blocked"))
        self.assertFalse(diagnosis["can_write_eng"] or diagnosis["supports_export"] or diagnosis["writes_files"])
        self.assertEqual([lane["operation_id"] for lane in diagnosis["operations"]],
                         [lane["operation_id"] for lane in lanes])
        self.assertFalse(diagnosis["reference_comparison"]["can_verify_target_format"])
        self.assert_refused(_WRITE_REQUIREMENTS_TOOL, self.c.guard() | {"operation_ids": [record["id"]]}, "UNKNOWN_OPERATION")
        self.assertEqual(self.state(), state)

        self.tool("set_contour_roles", self.c.guard() | {"assignments": [{"entity_id": rim[-1]["entity_id"], "role": "ignore"}]})
        for endpoint, arguments in ((_PAIR_POINT_TOOL, point_request), (_PAIR_REQUIREMENTS_TOOL, scope),
                                    (planar_reference._READ, mapping | {"comparison_hash": report["comparison_hash"], "limit": 1})):
            self.assert_refused(endpoint, arguments | self.c.guard(), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        self.tool("undo", self.c.guard())
        self.assert_refused(_PAIR_POINT_TOOL, point_request, "STALE_DOCUMENT")
        self.assert_refused(_PAIR_POINT_TOOL, point_request | self.c.guard(), "PREVIEW_MISMATCH")
        fresh = self.tool(planar_reference.v19._READ, self.identity(record) | {"limit": 1})
        self.assertNotEqual(fresh["review_hash"], review["review_hash"])
        self.assertEqual(fresh["replay_evidence_hash"], review["replay_evidence_hash"])
        self.assertEqual(project.read_bytes(), dict(state[-1])[project.name])

    def test_true_bulges_and_original_rim_shared_by_current_v19_probe_compare_and_requirements(self):
        self.check_reopened_workflow(far=False)

    def test_far_mirrored_reverse_lane_order_keeps_separate_scopes_and_difference(self):
        self.check_reopened_workflow(far=True)


class OfflineJDPNativeWorkflowTests(unittest.TestCase):
    loopback = registered.S22LReliefPlaybackTests
    setUp, state, call = loopback.setUp, loopback.state, loopback.call

    def tool(self, endpoint, **args):
        return self.call(endpoint, self.c.guard() | args)

    def assert_refused(self, endpoint, code, **args):
        before = self.state()
        response = self.call(endpoint, self.c.guard() | args, error=True)
        self.assertEqual(response["code"], code, response)
        self.assertTrue({"steps", "operations", "samples", "frames", "cited_actions", "plan_hash"}.isdisjoint(response))
        self.assertEqual(self.state(), before)

    def test_import_edited_jdp_declare_then_reopen_saved_two_stage_v10_before_sample_and_requirements(self):
        # Reuse the public asymmetric S20 surface in the same native JDP test
        # framing as S08. The authored crest is at column 3, row 1.
        height = grid_at(known=False)
        colors = bytes((11, 37, 75)) * (height.nx * height.ny)
        payload = grid_payload(height.nx, height.ny, origin=height.origin_xy_mm, pitch=height.pitch_xy_mm,
                               elevations=height.elevations, colors=colors)
        raw, _ = framed([("Relief", [("synthetic-asymmetric-surface", 256, payload)])])
        source = self.root / "合成非对称高度场.jdp"
        source.write_bytes(raw)
        imported = self.tool("import_jdp_height_grid", path=source.name, index=0)["height_grid"]
        grid_id = imported["id"]
        self.assertEqual((imported["z_basis"], imported["z_datum_mm"]), (SOURCE_Z, None))

        bounds = [3, 1, 4, 2]
        edit = {"grid_id": grid_id, "region": bounds, "operation": "add", "amount_mm": .25}
        edit_preview = self.tool("edit_height_grid", **edit)
        self.tool("edit_height_grid", **edit, preview=False, plan_hash=edit_preview["plan_hash"])
        edited = self.c.document.drawing.height_grids[0]
        self.assertNotEqual(edited.elevations, height.elevations)
        self.assertEqual(edited.color_triplets, colors)
        job = specification()
        self.assert_refused("preview_relief_finishing", "RELIEF_DESIGN_DATUM_REQUIRED", grid_id=grid_id, spec=job["setup"])
        self.assert_refused("preview_relief_process", "RELIEF_DESIGN_DATUM_REQUIRED", grid_id=grid_id, spec=job)

        declaration = self.tool("preview_height_grid_design_datum", grid_id=grid_id, z_datum_mm=-41.625, basis="drawing_reviewed")
        token = {key: declaration[key] for key in ("grid_id", "preview_id", "plan_hash")}
        confirmed = self.tool("confirm_height_grid_design_datum", **token, confirmed=True)
        self.assertFalse(declaration["work_zero_changed"] or confirmed["work_zero_changed"])
        self.assertEqual(declaration["unchanged_sampling"]["elevations_sha256"], sha256(edited.elevations).hexdigest())
        self.assertEqual(declaration["unchanged_sampling"]["before"], declaration["unchanged_sampling"]["after"])
        self.assertEqual(source.read_bytes(), raw)
        source.unlink()
        native = self.root / "显式设计基准.cad.json"
        self.tool("save_project_as", path=native.name)
        self.tool("open_project", path=native.name)
        grid = json.loads(native.read_bytes())["height_grids"][0]
        self.assertEqual((grid["id"], grid["z_basis"], grid["z_datum_mm"]), (grid_id, DESIGN_Z, -41.625))
        self.assertEqual(b64decode(grid["elevations_base64"]), edited.elevations)
        measured = self.call("get_height_grid", {"grid_id": grid_id, "document_id": self.c.document.id, "limit": 100})
        highest = max(measured["samples"], key=lambda row: row["z_mm"])
        self.assertEqual((highest["column"], highest["row"], highest["z_mm"]), (3, 1, 8.75))
        exact_peak = [origin + cell*pitch for origin, cell, pitch in zip(
            measured["origin_xy_mm"], (highest["column"], highest["row"]), measured["pitch_xy_mm"], strict=True)]
        self.assertEqual(exact_peak, [5.5, 5.5])
        self.assert_refused("confirm_height_grid_design_datum", "STALE_DOCUMENT", **token,
                            document_id=declaration["document_id"], expected_revision=declaration["revision"], confirmed=True)

        finish = self.tool("preview_relief_finishing", grid_id=grid_id, spec=job["setup"], limit=100)
        self.assertEqual(finish["parameters"]["frame"]["design_height_at_stock_top_mm"], 10.)
        self.assertTrue(any(s["motion"] == "cut" and s["start_mm"][2] != s["end_mm"][2] for s in finish["steps"]))
        trial = self.tool("preview_relief_process", grid_id=grid_id, spec=job, limit=100)
        self.assertEqual([phase["kind"] for phase in trial["stages"]], ["rough", "finish"])
        self.assertEqual(trial["source_plan_hash"], finish["plan_hash"])
        record = self.tool("cam_commit_relief_process", grid_id=grid_id, spec=job, plan_hash=trial["plan_hash"],
                           request_id="synthetic-jdp-two-stages")
        operation_id = record["operation_id"]
        saved = self.root / "原生粗精.cad.json"
        self.tool("save_project_as", path=saved.name)
        saved_bytes = saved.read_bytes()
        document = json.loads(saved_bytes)
        self.assertEqual(document["schema_version"], 10)
        self.assertEqual(b64decode(document["height_grids"][0]["elevations_base64"]), edited.elevations)
        self.assertNotIn("steps", document["cam_operations"][0])
        self.tool("open_project", path=saved.name)
        status = self.state()
        current = self.tool("cam_read_relief_process", operation_id=operation_id, limit=100)
        self.assertEqual(current["steps"], trial["steps"])
        self.assertEqual(current["stages"], trial["stages"])
        self.assertNotEqual(current["plan_hash"], trial["plan_hash"])
        # Source grid heights are analytic test data, not inferred from toolpaths.
        peak, neighbour, corner = [4.75, -.5], [7.25, 1.], [-2.5, -1.75]
        base = {"operation_id": operation_id, "source_plan_hash": current["plan_hash"],
                "spec": {"points_work_mm": [peak, neighbour, corner]}}
        overview = self.tool(_RELIEF_POINT_TOOL, **base)
        query = base | {"playback_hash": overview["playback_hash"]}
        first = self.tool(_RELIEF_FRAME_TOOL, **query, frame_index=0)
        last = self.tool(_RELIEF_FRAME_TOOL, **query, frame_index=overview["frame_count"]-1)
        self.assertEqual([row["status"] for row in first["samples"]], ["unreached"] * 3)
        self.assertEqual(first["cited_actions"], [])
        self.assertEqual([row["status"] for row in last["samples"]], ["lowered", "lowered", "unreached"])
        self.assertEqual(last["frame"]["stage_kind"], "finish")
        self.assertEqual(last["samples"][2]["z_mm"], 0.)
        self.assertGreaterEqual(last["samples"][0]["z_mm"], 8.75-10.)
        self.assertGreater(last["samples"][0]["z_mm"], last["samples"][1]["z_mm"])

        actions = list(current["steps"])
        cursor = current["next_offset"]
        while cursor is not None:
            next_page = self.tool("cam_read_relief_process", operation_id=operation_id, plan_hash=current["plan_hash"],
                                  offset=cursor, limit=100)
            actions.extend(next_page["steps"])
            cursor = next_page["next_offset"]
        with localcontext() as ctx:
            ctx.prec = 80
            radius = Decimal.from_float(job["setup"]["tool"]["diameter_mm"])/2
            for xy, observed in zip((peak, neighbour, corner), last["samples"], strict=True):
                eligible = [(i, depth) for i, step in enumerate(actions) if (depth := event_depth(
                    xy, SimpleNamespace(**step), radius)) is not None]
                nominal = min((z for _, z in eligible), default=Decimal(0))
                self.assertGreaterEqual(Decimal.from_float(observed["z_mm"]) + Decimal("1e-28"), nominal)
                self.assertLessEqual(Decimal.from_float(observed["z_mm"]) - nominal, Decimal("1e-9"))
                self.assertEqual(observed["first_contact_action_index"], eligible[0][0] if eligible else None)
                lowering = observed["last_lowering_action_index"]
                if eligible:
                    self.assertLessEqual(dict(eligible)[lowering]-nominal, Decimal("1e-9"))
                else:
                    self.assertIsNone(lowering)
        self.assertTrue(all(row["motion"] in ("approach", "cut") for row in last["cited_actions"]))
        for row in last["cited_actions"]:
            self.assertEqual({k: v for k, v in row.items() if k != "source_s19_action_index"}, actions[row["index"]])
            original = finish["steps"][row["source_s19_action_index"]]
            self.assertEqual((row["row_index"], row["motion"]), (original["row_index"], original["motion"]))
            for endpoint in ("start_mm", "end_mm"):
                self.assertEqual(row[endpoint][:2], original[endpoint][:2])
                if row["stage_kind"] == "finish":
                    self.assertEqual(row[endpoint][2], original[endpoint][2])
        report = self.tool(_WRITE_REQUIREMENTS_TOOL, operation_ids=[operation_id])
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["writes_files"] or report["can_write_eng"])
        self.assertEqual([row["source_hash"] for row in report["operations"]], [current["plan_hash"]])
        self.assertTrue({"ENG_TARGET_COMPATIBILITY_UNVERIFIED", "ENG_VARIABLE_Z_CUT_UNVERIFIED",
                         "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED"} <= {req["code"] for req in report["requirements"]})
        self.assertEqual(self.state(), status)

        change = self.tool("preview_height_grid_design_datum", grid_id=grid_id, z_datum_mm=-3., basis="operator_confirmed")
        self.assertEqual(change["dependent_relief_operation_ids"], [operation_id])
        self.tool("confirm_height_grid_design_datum",
                  **{key: change[key] for key in ("grid_id", "preview_id", "plan_hash")}, confirmed=True)
        self.assert_refused(_RELIEF_POINT_TOOL, "STALE_OPERATION", **base)
        self.assert_refused(_WRITE_REQUIREMENTS_TOOL, "STALE_OPERATION", operation_ids=[operation_id])
        self.tool("undo")
        self.assert_refused(_RELIEF_POINT_TOOL, "PREVIEW_MISMATCH", **base)
        restored = self.tool("cam_read_relief_process", operation_id=operation_id, limit=100)
        self.assertEqual(restored["steps"], current["steps"])
        self.assertNotEqual(restored["plan_hash"], current["plan_hash"])
        self.assertEqual(saved.read_bytes(), saved_bytes)


if __name__ == "__main__":
    unittest.main()
