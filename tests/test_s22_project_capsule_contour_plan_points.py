"""Synthetic persisted R12 capsules: analytical signed-arc point evidence and strict bindings."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, capsule_contour_probe, planar_playback, storage
from engraving.commands import Commands
import test_s21_project_capsule_contour_plan as archive

_TOOL = "inspect_project_capsule_contour_plan_points"
_AXES = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def independent_hit(point, step, cutter_radius):
    """Use exact directional half-plane and endpoint tests, not ArcSweep or playback."""
    p = tuple(map(F, point))
    a, b = (tuple(map(F, step[key][:2])) for key in ("start_mm", "end_mm"))

    def d2(a, b):
        return sum((x-y)**2 for x, y in zip(a, b, strict=True))

    r2 = cutter_radius**2
    if step["type"] == "arc":
        angle = (step["start_angle_deg"] + step["sweep_deg"]/2) % 360
        outward = _AXES[angle]
        center = tuple(map(F, step["center_mm"][:2]))
        if sum((x-c)*sign for x, c, sign in zip(p, center, outward, strict=True)) >= 0:
            r = F(step["radius_mm"])
            return max(0, r-cutter_radius)**2 <= d2(p, center) <= (r+cutter_radius)**2
        return min(d2(p, a), d2(p, b)) <= r2
    delta = tuple(v-u for u, v in zip(a, b, strict=True))
    t = sum((x-u)*d for x, u, d in zip(p, a, delta, strict=True)) / sum(d*d for d in delta)
    t = max(0, min(t, 1))
    projected = tuple(u + t*d for u, d in zip(a, delta, strict=True))
    return d2(p, projected) <= r2


class CapsuleContourPointTests(unittest.TestCase):
    setUp = archive.S21ProjectCapsuleContourPlanTests.setUp
    tool = archive.S21ProjectCapsuleContourPlanTests.tool
    state = archive.S21ProjectCapsuleContourPlanTests.state
    fixture = archive.S21ProjectCapsuleContourPlanTests.fixture
    spec = archive.S21ProjectCapsuleContourPlanTests.spec
    request = archive.S21ProjectCapsuleContourPlanTests.request
    preview = archive.S21ProjectCapsuleContourPlanTests.preview
    identity = archive.S21ProjectCapsuleContourPlanTests.identity
    save = archive.S21ProjectCapsuleContourPlanTests.save
    open = archive.S21ProjectCapsuleContourPlanTests.open
    refuse = archive.S21ProjectCapsuleContourPlanTests.refuse

    def project(self, mirror, *, only_cutter_center_fits=False):
        self.c = Commands()
        anchor = (571639.375, -409130.625) if mirror else (-27.25, 38.375)
        matrix = ((0, 1), (1, 0)) if mirror else ((1, 0), (0, 1))
        edges, _, centers = self.fixture(anchor, matrix, mirrored=mirror)
        origin = anchor[0] - 2.125, anchor[1] + 2.375
        if mirror:
            edges = edges[1:] + edges[:1]
        spec = self.spec(origin, "inside" if mirror else "outside")
        if only_cutter_center_fits:
            # Horizontal outside profile: left compensated extreme is
            # the first end center minus (6.25 + 3.75/2). The source and
            # every centerline point fit; the additional cutter disk does not.
            spec["stock_bounds_mm"][0] = centers[3][0] - origin[0] - (6.25 + 3.75/2)
        req, _ = self.preview(edges, spec, name="自建原件 轮廓")
        record = self.tool(archive._CONFIRM, req)["plan"]
        old_id = self.identity(record)
        before_save = self.tool(archive._READ, old_id | {"limit": 100})
        filename = "反射圆.cad.json" if mirror else "近处圆.cad.json"
        self.assertEqual(self.save(filename)["schema_version"], 14)
        self.open(filename)
        identity = self.identity(record)
        review = self.tool(archive._READ, identity | {"limit": 100})
        self.assertNotEqual(review["review_hash"], before_save["review_hash"])
        request = identity | {"review_hash": review["review_hash"]}
        return request, review, record, before_save

    def _samples(self, review):
        first = review["steps"][:6]
        arc = next(step for step in first if step["type"] == "arc")
        center = arc["center_mm"][:2]
        mid = (arc["start_angle_deg"] + arc["sweep_deg"]/2) % 360
        outward = _AXES[mid]
        axis = 0 if outward[0] else 1
        cutter = review["tool"]["diameter_mm"]/2

        def radial(distance):
            return [v + distance*n for v, n in zip(center, outward, strict=True)]

        exact_tangent = radial(arc["radius_mm"] + cutter)
        beyond_tangent = exact_tangent.copy()
        beyond_tangent[axis] = nextafter(exact_tangent[axis], inf if outward[axis] > 0 else -inf)
        touched_before_cut = first[0]["end_mm"][:2]
        xmin,ymin,_,_ = review["stock"]["bounds_work_mm"]
        return [radial(arc["radius_mm"]), exact_tangent, beyond_tangent, center,
                radial(-arc["radius_mm"]), touched_before_cut, [xmin,ymin]]

    def test_persisted_near_and_far_mirrored_true_arc_finite_footprint_exact_tangency_and_actual_witnesses(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                request, review, plan, past = self.project(mirror)
                cut_r = F(review["tool"]["diameter_mm"])/2
                cuts = [step for step in review["steps"] if step["motion"] == "cut"]
                self.assertEqual({arc["sweep_deg"] for arc in cuts if arc["type"] == "arc"}, {-180. if mirror else 180.})
                points = self._samples(review)
                request = request | {"points_work_xy_mm": points}
                before = self.state()
                with (patch.object(self.c, "_project_capsule_contour_plan_snapshot",
                                   wraps=self.c._project_capsule_contour_plan_snapshot) as build,
                      patch.object(storage, "save_project", side_effect=AssertionError("sample wrote project")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("sample reopened DXF"))):
                    actual = self.tool(_TOOL, request)
                    build.assert_called_once()
                self.assertEqual(actual, self.c.inspect_project_capsule_contour_plan_points(**request))
                self.assertEqual(actual["scope"], capsule_contour_probe.SCOPE)
                self.assertEqual(actual["source_review_hash"], review["review_hash"])
                self.assertEqual(actual["source_model_hash"], review["current_model_hash"])
                self.assertEqual(actual["source_edges"], plan["recipe"]["edges"])
                self.assertEqual(actual["cut_sources"], review["cut_sources"])
                self.assertEqual(actual["point_action_checks"], len(points) * len(cuts))
                self.assertEqual(actual["probe_hash"], cam.canonical_digest({k: v for k, v in actual.items() if k != "probe_hash"}))
                self.assertEqual(actual["evaluated_motion"], "cut_only")
                for flag in ("physical_verified", "coverage_verified", "machine_ready", "writes_files",
                             "supports_export", "active_cam_operation"):
                    self.assertIs(actual[flag], False)
                self.assertEqual(self.tool("cam_list", {"document_id": self.c.document.id})["operations"], [])
                self.assertEqual(len(actual["frames"]), 4)
                for i, frame in enumerate(actual["frames"]):
                    self.assertIsNone(frame["stage_id"])
                    for index, sample in enumerate(frame["samples"]):
                        point = points[index]
                        self.assertEqual((index, point), (sample["index"], sample["xy_mm"]))
                        hits = [step for step in cuts if step["path_ref"][0] < i and independent_hit(point, step, cut_r)]
                        first = hits[0] if hits else None
                        lower = min(hits, key=lambda step: (step["end_mm"][2], step["index"]), default=None)
                        self.assertEqual(sample["status"], "lowered" if lower else "unreached")
                        self.assertEqual(sample["z_mm"], lower["end_mm"][2] if lower else 0.)
                        self.assertEqual(sample["first_contact_action_index"], first["index"] if first else None)
                        self.assertEqual(sample["last_lowering_action_index"], lower["index"] if lower else None)
                nominal = actual["frames"][-1]["samples"]
                self.assertEqual([row["status"] for row in nominal],
                                 ["lowered", "lowered", "unreached", "unreached", "unreached", "lowered", "unreached"])
                self.assertEqual(nominal[5]["first_contact_action_index"], 1)
                # At the chosen apex the original matching signed arc is
                # essential: its chord and a sweep toward the opposite side
                # of the original diameter both miss. Verify the original ID.
                by_index = {record["action_index"]: record for record in actual["cut_sources"]}
                travel = review["steps"][nominal[0]["first_contact_action_index"]]
                self.assertEqual(travel["type"], "arc")
                self.assertIsNone(by_index.get(0))
                self.assertIsNone(by_index.get(5))
                self.assertEqual(plan["recipe"]["edges"][by_index[travel["index"]]["edge_index"]]["entity_id"],
                                 by_index[travel["index"]]["entity_id"])
                self.assertFalse(independent_hit(points[0], travel | {"type": "line"}, cut_r))
                self.assertFalse(independent_hit(points[0], travel | {"sweep_deg": -travel["sweep_deg"]}, cut_r))
                self.assertEqual(self.state(), before)
                self.refuse(_TOOL, request | {"review_hash": past["review_hash"]}, "PREVIEW_MISMATCH")
                self.refuse(_TOOL, request | {"review_hash": review["current_model_hash"]}, "PREVIEW_MISMATCH")
                self.refuse("inspect_eng_write_preflight", {"operation_ids": [plan["id"]], **self.c.guard()},
                            "UNKNOWN_OPERATION")

    def test_strict_points_late_tail_tampered_actions_source_mapping_and_revision_refuse_all(self):
        request, review, _, _ = self.project(False)
        request |= {"points_work_xy_mm": self._samples(review)[:2]}
        for points in ([], [[0, 0]]*2, [[0., 0.], [-0., 0.]], [[9007199254740993, 0]], [[float("inf"), 0]], [
                [index, 0] for index in range(capsule_contour_probe.MAX_POINTS + 1)]):
            with self.subTest(points=points):
                if not points or len(points) > capsule_contour_probe.MAX_POINTS or points[0][0] == inf:
                    with self.assertRaises(ToolError):
                        self.tool(_TOOL, request | {"points_work_xy_mm": points})
                else:
                    self.refuse(_TOOL, request | {"points_work_xy_mm": points}, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"points_work_xy_mm":[[True, 0]]})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"path": "unrelated.dxf"})
        upper = review["stock"]["bounds_work_mm"][2]
        self.refuse(_TOOL, request | {"points_work_xy_mm":[[0, 0], [nextafter(upper, inf), 0]]},
                    "PLANAR_PROBE_OUTSIDE_STOCK")

        c = self.c
        original = c._project_capsule_contour_plan_snapshot
        for tamper, code in (("tail", "INVALID_PLANAR_PLAYBACK_PATH"), ("actual", "PREVIEW_MISMATCH"),
                             ("source", "PREVIEW_MISMATCH")):
            def broken(*args, **kwargs):
                (op, rep, bindings), summary, doc, drawing = original(*args, **kwargs)
                if tamper == "tail":
                    steps = (*op.steps[:-1], replace(op.steps[-1], end=(*op.steps[-1].end[:2], -1.0)))
                    op = replace(op, steps=steps)
                elif tamper == "actual":
                    steps = list(op.steps)
                    i = next(i for i, step in enumerate(steps) if step.arc is not None)
                    steps[i] = replace(steps[i], arc=replace(steps[i].arc, sweep=-steps[i].arc.sweep))
                    op = replace(op, steps=tuple(steps))
                else:
                    bindings = [*bindings[:-1], bindings[-1] | {"reverse": not bindings[-1]["reverse"]}]
                return (op, rep, bindings), summary, doc, drawing

            with self.subTest(tamper=tamper), patch.object(c, "_project_capsule_contour_plan_snapshot", side_effect=broken):
                self.refuse(_TOOL, request, code)

        actual = planar_playback.probe_capsule_cuts

        def late_revision(*args):
            output = actual(*args)
            c.create_circle((71, -4), 1.0, **c.guard())
            return output

        with patch.object(planar_playback, "probe_capsule_cuts", side_effect=late_revision):
            error = self.tool(_TOOL, request, error=True)
            self.assertEqual(error["code"], "STALE_DOCUMENT")
            self.assertNotIn("frames", error)
        self.refuse(_TOOL, request, "STALE_DOCUMENT")
        self.refuse(_TOOL, request | c.guard(), "PREVIEW_MISMATCH")
        c.update_layer("Original right half", frozen=True, **c.guard())
        self.refuse(_TOOL, request | c.guard(), "STALE_PROJECT_CAPSULE_PLAN_SOURCE")

    def test_s17_cutter_center_only_stock_not_promoted_to_s22_disk_validation(self):
        request, review, _, _ = self.project(False, only_cutter_center_fits=True)
        self.assertEqual(review["stock_verification"], "exact_cutter_center_xy_bounds_only")
        left, low, right, high = review["stock"]["bounds_work_mm"]
        middle = [(left+right)/2, (low+high)/2]
        self.refuse(_TOOL, request | {"points_work_xy_mm": [middle]}, "INVALID_PLANAR_PLAYBACK_PATH")


if __name__ == "__main__":
    unittest.main()
