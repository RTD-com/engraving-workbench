"""Registered MCP, normal v21 archive, exact nominal workpiece XY cut witnesses."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, rectangle_contour_plan, rectangle_contour_toolpath, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_s21_project_rectangle_contour_plan as archive

_TOOL = "inspect_project_rectangle_contour_plan_points"
_UNIT = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def _hit(point, step, radius):
    """Independent exact distance to a finite axis line or signed quadrant."""
    p = tuple(map(F, point))
    a, b = (tuple(map(F, step[key][:2])) for key in ("start_mm", "end_mm"))
    if step["type"] == "arc":
        lo = _UNIT[step["start_angle_deg"]]
        hi = _UNIT[(step["start_angle_deg"] + step["sweep_deg"]) % 360]
        d = _sub(p, tuple(map(F, step["center_mm"][:2])))
        if _dot(d, lo) >= 0 and _dot(d, hi) >= 0:
            r = F(step["radius_mm"])
            return max(0, r - radius)**2 <= _dot(d, d) <= (r + radius)**2
        return any(_dot(q, q) <= radius**2 for q in (_sub(p, a), _sub(p, b)))
    d = _sub(b, a)
    u = max(0, min(1, _dot(_sub(p, a), d) / _dot(d, d)))
    v = tuple(x - y - u * delta for x, y, delta in zip(p, a, d, strict=True))
    return _dot(v, v) <= radius**2


class RectangleContourPointTests(unittest.TestCase):
    Support = archive.ProjectRectangleContourPlanTests
    setUp, tool, state, draw = Support.setUp, Support.tool, Support.state, Support.draw
    request, save, identify, approve = Support.request, Support.save, Support.identify, Support.approve

    def _refuse(self, args, code):
        before = self.state()
        error = self.tool(_TOOL, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"frames", "cut_sources", "probe_hash"}.isdisjoint(error))
        self.assertEqual(self.state(), before)

    def _project(self, origin=(0., 0.), mirror=False, *, compensation="outside", center_only=False):
        self.c = Commands()
        receipt, corners = self.draw(origin, mirror)
        bounds = [(-43.875 if mirror else .125), .125, (-.125 if mirror else 43.875), 28.875]
        args = self.request(receipt, origin, mirror, compensation=compensation,
                            **({"stock_bounds_mm": bounds} if center_only else {}))
        plan, trial = self.approve(args)
        before = self.tool(archive._READ, self.identify(plan) | {"limit": 100})
        target = self.save("明确样点的四原线.cad.json")
        self.tool("open_project", {"path": target.name, **self.c.guard()})
        new = self.identify(plan)
        first = self.tool(archive._READ, new | {"limit": 1})
        review = self.tool(archive._READ, new | {"limit": 100, "review_hash": first["review_hash"]})
        self.assertNotEqual(before["review_hash"], first["review_hash"])
        self.assertEqual(review["steps"], trial["steps"])
        self.assertEqual(review["cut_sources"], trial["cut_sources"])
        points_request = new | {"review_hash": review["review_hash"]}
        return points_request, review, plan, receipt, corners, before["review_hash"]

    def _compare(self, report, review, points, plan, receipt):
        cuts = [step for step in review["steps"] if step["motion"] == "cut"]
        r = F(review["tool"]["diameter_mm"]) / 2
        self.assertEqual(report["scope"], rectangle_contour_plan.PROBE_SCOPE)
        self.assertEqual(report["source_model_hash"], review["current_model_hash"])
        self.assertEqual(report["operation_id"], review["operation_id"])
        self.assertEqual(report["source_review_hash"], review["review_hash"])
        self.assertEqual(report["record_hash"], plan["record_hash"])
        self.assertEqual(report["source_edges"], plan["recipe"]["edges"])
        self.assertEqual(report["cut_sources"], review["cut_sources"])
        self.assertEqual(report["point_action_checks"], len(points) * len(cuts))
        self.assertEqual(report["probe_hash"], cam.canonical_digest({k: v for k, v in report.items() if k != "probe_hash"}))
        self.assertEqual(report["evaluated_motion"], "cut_only")
        self.assertTrue(all(report[k] is False for k in ("coverage_verified", "physical_verified", "machine_ready",
                                                        "active_cam_operation", "supports_export", "writes_files")))
        self.assertTrue({i for cut in report["cut_sources"] for i in cut["entity_ids"]}.isdisjoint(
            [row["id"] for row in receipt["entities"][-2:]]
        ))
        self.assertEqual(report["frame_count"], 4)
        for frame_i, frame in enumerate(report["frames"]):
            self.assertIsNone(frame["stage_id"])
            self.assertEqual(len(frame["samples"]), len(points))
            for i, (point, sample) in enumerate(zip(points, frame["samples"], strict=True)):
                hits = [step for step in cuts if step["path_ref"][0] < frame_i and _hit(point, step, r)]
                first = hits[0] if hits else None
                deepest = min(hits, key=lambda row: (row["end_mm"][2], row["index"]), default=None)
                self.assertEqual(sample, {
                    "index": i, "xy_mm": point, "status": "lowered" if deepest else "unreached",
                    "z_mm": deepest["end_mm"][2] if deepest else 0.,
                    "first_contact_action_index": first["index"] if first else None,
                    "last_lowering_action_index": deepest["index"] if deepest else None,
                })

    def test_exact_quarters_near_translated_and_mirrored_no_chord_reverse_or_circle(self):
        baseline = None
        for origin, mirror in (((0., 0.), False), ((-850001.125, 765071.25), False),
                               ((-850001.125, 765071.25), True)):
            with self.subTest(origin=origin, clockwise=mirror):
                self.setUp()  # Separate archive and MCP workspace for each fixture.
                request, review, plan, receipt, _, old_review = self._project(origin, mirror)
                arc = next(step for step in review["steps"] if step["type"] == "arc")
                signs = (-1 if mirror else 1, -1)
                cx, cy, _ = arc["center_mm"]
                near_arc_only = [cx + 2.625 * signs[0], cy - 2.625]
                tangent = [cx + 3.75 * signs[0], cy]
                beyond = [nextafter(tangent[0], inf * signs[0]), cy]
                points = [near_arc_only, tangent, beyond, [10. * signs[0], 11.],
                          review["steps"][0]["end_mm"][:2], review["stock"]["bounds_work_mm"][:2]]
                request |= {"points_work_xy_mm": points}
                prior = self.state()
                with (patch.object(self.c, "_rectangle_contour_toolpath_snapshot",
                                   wraps=self.c._rectangle_contour_toolpath_snapshot) as snapshot,
                      patch.object(storage, "save_project", side_effect=AssertionError("probe wrote a file")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("probe imported a file"))):
                    report = self.tool(_TOOL, request)
                    snapshot.assert_called_once()
                self.assertEqual(report, self.c.inspect_project_rectangle_contour_plan_points(**request))
                self.assertEqual(self.state(), prior)
                self.assertEqual(self.tool("cam_list", {"document_id": self.c.document.id})["operations"], [])
                self._compare(report, review, points, plan, receipt)
                self.assertEqual({a["sweep_deg"] for a in review["steps"] if a["type"] == "arc"},
                                 {-90. if mirror else 90.})
                final = report["frames"][-1]["samples"]
                self.assertEqual([row["status"] for row in final], ["lowered", "lowered", "unreached",
                                                                  "unreached", "lowered", "unreached"])
                self.assertEqual(final[4]["first_contact_action_index"], 1)
                self.assertEqual(final[0]["first_contact_action_index"], arc["index"])
                self.assertEqual(final[0]["last_lowering_action_index"], arc["index"] + 20)
                self.assertFalse(_hit(near_arc_only, arc | {"type": "line"}, F(15, 8)))
                self.assertFalse(_hit(near_arc_only, arc | {"sweep_deg": -arc["sweep_deg"]}, F(15, 8)))
                labels = {cut["action_index"]: cut for cut in report["cut_sources"]}
                self.assertEqual(labels[arc["index"]]["entity_ids"], [edge["entity_id"] for edge in plan["recipe"]["edges"][:2]])
                self.assertIsNone(labels.get(0))
                self.assertIsNone(labels.get(9))
                if baseline is None:
                    baseline = report["frames"]
                elif not mirror:
                    self.assertEqual(report["frames"], baseline)
                self._refuse(request | {"review_hash": old_review}, "PREVIEW_MISMATCH")
                self._refuse(request | {"review_hash": review["current_model_hash"]}, "PREVIEW_MISMATCH")

    def test_inside_existing_inset_and_exact_stock_without_geometry_or_arc_changes(self):
        request, review, plan, receipt, _, _ = self._project(compensation="inside")
        self.assertEqual(review["corner_policy"], "exact_inset_intersection")
        self.assertEqual({row["type"] for row in review["steps"]}, {"line"})
        points = [[12., 2.], [12., nextafter(2., -inf)], [10., 11.], [42., 16.], [2., 2.]]
        result = self.tool(_TOOL, request | {"points_work_xy_mm": points})
        self._compare(result, review, points, plan, receipt)
        self.assertEqual([r["status"] for r in result["frames"][-1]["samples"]],
                         ["lowered", "unreached", "unreached", "lowered", "unreached"])
        self.assertTrue(all(row["source_kind"] == "parallel_edge" and len(row["entity_ids"]) == 1
                            for row in result["cut_sources"]))

    def test_centerline_only_stock_cannot_be_used_even_for_point_far_from_offending_motion(self):
        request, review, _, _, _, _ = self._project(center_only=True)
        self.assertEqual(review["stock_verification"], "exact_cutter_center_xy_bounds_only")
        self._refuse(request | {"points_work_xy_mm": [[23., 15.]]}, "INVALID_PLANAR_PLAYBACK_PATH")

    def test_invalid_points_absent_or_wrong_record_and_source_changes_refuse_every_frame(self):
        request, review, plan, _, _, _ = self._project()
        request |= {"points_work_xy_mm": [[10, 11], [5, 0]]}
        for raw in ([[True, 0]], [[inf, 0]], [], [[i, 0] for i in range(rectangle_contour_plan.MAX_PROBE_POINTS + 1)]):
            with self.subTest(raw=raw), self.assertRaises(ToolError):
                self.tool(_TOOL, request | {"points_work_xy_mm": raw})
        for raw in ([[0., 0.], [-0., 0.]], [[9007199254740993, 0]]):
            self._refuse(request | {"points_work_xy_mm": raw}, "INVALID_ARGUMENT")
        with self.assertRaises(WorkbenchError) as error:
            self.c.inspect_project_rectangle_contour_plan_points(**(request | {"review_hash": None}))
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, {k: v for k, v in request.items() if k != "review_hash"})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"path": "不能读取其它文件.cad.json"})
        xmax = review["stock"]["bounds_work_mm"][2]
        self._refuse(request | {"points_work_xy_mm": [[10., 11.], [nextafter(xmax, inf), 0.]]},
                     "PLANAR_PROBE_OUTSIDE_STOCK")
        for name, val in (("plan_id", "0"*32), ("name", "不匹配的名称"), ("record_hash", "0"*64)):
            self._refuse(request | {name: val}, "PROJECT_RECTANGLE_PLAN_MISMATCH")
        edge = plan["recipe"]["edges"][1]["entity_id"]
        for change in (lambda: self.c.set_contour_roles([{"entity_id": edge, "role": "outline"}], **self.c.guard()),
                       lambda: self.c.update_layer("0", locked=True, **self.c.guard()),
                       lambda: self.c.update_layer("0", off=True, **self.c.guard()),
                       lambda: self.c.move_entities([edge], (.125, 0.), **self.c.guard())):
            change()
            with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("stale engine ran")):
                self._refuse(request | self.c.guard(), "STALE_PROJECT_RECTANGLE_PLAN_SOURCE")
            self.c.undo(**self.c.guard())
            self._refuse(request, "STALE_DOCUMENT")
            self._refuse(request | self.c.guard(), "PREVIEW_MISMATCH")
        self.tool(archive._REMOVE, self.identify(plan) | {"confirmed": True})
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("missing plan reached engine")):
            self._refuse(request | self.c.guard(), "PROJECT_RECTANGLE_PLAN_MISMATCH")

    def test_bad_late_action_hash_edge_binding_and_reentrant_revision_no_frames(self):
        request, _, _, _, _, _ = self._project()
        request |= {"points_work_xy_mm": [[10., 11.], [5., 0.]]}
        base = self.c._rectangle_contour_toolpath_snapshot
        for mutation, code in (("tail", "INVALID_PLANAR_PLAYBACK_PATH"), ("direction", "PREVIEW_MISMATCH"),
                               ("bindings", "PREVIEW_MISMATCH")):
            def broken(*a, **kw):
                op, report, labels = base(*a, **kw)
                steps = list(op.steps)
                if mutation == "tail":
                    steps[-1] = replace(steps[-1], end=(*steps[-1].end[:2], -1.))
                elif mutation == "direction":
                    i = next(i for i, step in enumerate(steps) if step.arc is not None)
                    steps[i] = replace(steps[i], arc=replace(steps[i].arc, sweep=-steps[i].arc.sweep))
                else:
                    labels = [*labels[:-1], labels[-1] | {"entity_ids": labels[-1]["entity_ids"][::-1]}]
                return replace(op, steps=tuple(steps)), report, labels

            with (self.subTest(mutation=mutation),
                  patch.object(self.c, "_rectangle_contour_toolpath_snapshot", side_effect=broken),
                  patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("bad path evaluated"))):
                self._refuse(request, code)
        actual = planar_playback._PreparedProbe.evaluate

        def changed(prepared):
            frames = actual(prepared)
            self.c.create_circle((50., 45.), 1., **self.c.guard())
            return frames

        with patch.object(planar_playback._PreparedProbe, "evaluate", changed):
            error = self.tool(_TOOL, request, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertTrue({"frames", "probe_hash"}.isdisjoint(error))


if __name__ == "__main__":
    unittest.main()
