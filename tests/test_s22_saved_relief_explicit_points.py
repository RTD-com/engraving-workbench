"""Registered v10 exact-work-point playback: native gray input, reopen and continuous-motion evidence."""

from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from math import inf, nextafter
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_playback
from engraving.commands import Commands
from test_relief import png
from test_s19_relief_rectangular_keepout import fixture as keepout_grid, process as keepout_process
from test_s20_relief_process import specification
from test_s20_two_tool_relief import two_tools
from test_s22_planar_playback import BASE, configured
from test_s22_relief_playback import event_depth as continuous_depth
import test_s22_l_relief_playback as registered

_INSPECT = "inspect_relief_playback_explicit_points"
_READ = "read_relief_playback_explicit_points_frame"
_SPACING = {"sample_spacing_mm": [.93, 1.07]}
_FAR = (622_439.375, -571_286.1875)


class S22SavedReliefExplicitPointTests(unittest.TestCase):
    base = registered.S22LReliefPlaybackTests
    setUp, state, call, install = base.setUp, base.state, base.call, base.install

    def mcp(self, method, **kw):
        return self.call(method, self.c.guard() | kw)

    def fixture(self, *, shift=(0., 0.), modes=("rough", "finish"), keep_disabled=False):
        sx, sy = shift
        data = tuple(tuple(137 if (x, y) == (3, 2) else 43+4*x+3*y for x in range(7))
                     for y in range(4, -1, -1))
        path = self.root / "自编斜坡不对称高点.png"
        path.write_bytes(png(data))
        made = self.mcp("import_gray_height_grid", path=path.name, width_mm=13.5, height_mm=6.,
                        z_min_mm=0., z_max_mm=15.9375, origin_xy_mm=[sx-2., sy+4.],
                        z_datum_mm=-44.25, name="仅合成自编灰阶")["height_grid"]
        self.assertEqual((made["nx"], made["ny"], made["z_basis"]), (7, 5, "declared_design_datum"))
        spec = specification(shift)
        for stage in spec["stages"]:
            stage["enabled"] = stage["kind"] in modes
            if modes == ("finish",) and stage["kind"] == "finish":
                stage["max_stepdown_mm"] = 9.
        if not keep_disabled:
            spec["stages"] = [stage for stage in spec["stages"] if stage["enabled"]]
        draft = self.mcp("preview_relief_process", grid_id=made["id"], spec=spec, limit=4)
        oid = self.mcp("cam_commit_relief_process", grid_id=made["id"], spec=spec, plan_hash=draft["plan_hash"],
                       request_id="native-explicit-points")["operation_id"]
        native = self.root / f"自编原矩形 {len(list(self.root.iterdir()))}.cad.json"
        self.mcp("save_project_as", path=native.name)
        saved = json.loads(native.read_bytes())
        self.assertEqual(saved["schema_version"], 10)
        self.assertNotIn("steps", saved["cam_operations"][0])
        path.unlink()
        self.mcp("open_project", path=native.name)
        first = self.mcp("cam_read_relief_process", operation_id=oid, limit=4)
        self.assertEqual(first["steps"], draft["steps"])
        return first, made, spec

    def request(self, native, points):
        return self.c.guard() | {"operation_id": native["operation_id"], "source_plan_hash": native["plan_hash"],
                                 "spec": {"points_work_mm": points}}

    def reject(self, method, request, code):
        before = self.state()
        reply = self.call(method, request, error=True)
        self.assertEqual(reply["code"], code, reply)
        self.assertTrue({"frame", "frames", "samples", "cited_actions", "playback_hash"}.isdisjoint(reply), reply)
        self.assertEqual(self.state(), before)
        return reply

    @staticmethod
    def virtual_exclusive(frozen):
        params = frozen.preview.source.parameters
        left, low, right, _ = params["bounds_work_mm"]
        cutter = params["tool"]["diameter_mm"] / 2
        steps = [step.line for step in frozen.steps]
        with localcontext() as ctx:
            ctx.prec = 80
            for move in steps:
                a, b = move.start_mm, move.end_mm
                if (move.motion != "connect" or a[0] != b[0] or min(a[1], b[1]) <= low or a[1] == b[1]):
                    continue
                x = a[0] + (cutter*.999 if a[0]-left > right-a[0] else -cutter*.999)
                xy = [x, (a[1]+b[1])/2]
                if (left <= x <= right and abs(F(x)-F(a[0])) < F(cutter)
                        and all(continuous_depth(xy, action, D.from_float(cutter)) is None for action in steps)):
                    return xy
        raise AssertionError("The fixture requires an evaluated point within virtual transit only.")

    def verify_pages(self, frozen, req, summary):
        frames = summary["frames"]
        points = req["spec"]["points_work_mm"]
        cutter = D.from_float(summary["tool"]["diameter_mm"]) / 2
        path = frozen.preview.source
        self.assertEqual(summary["source_s19_plan_hash"], path.plan_hash)
        by_layer = {layer.first_step_index: layer for stage in frozen.preview.stages for layer in stage.layers}
        used_lowering = set()
        with localcontext() as ctx:
            ctx.prec = 80
            contacts = [[(i, z) for i, row in enumerate(frozen.steps)
                         if (z := continuous_depth(xy, row.line, cutter)) is not None] for xy in points]
        for i, frame in enumerate(frames):
            a = req | {"frame_index": i, "playback_hash": summary["playback_hash"]}
            rows = self.call(_READ, a | {"limit": 100})
            self.assertEqual(rows["frame"], frame)
            self.assertEqual([s["xy_mm"] for s in rows["samples"]], points)
            cites = set()
            for j, s in enumerate(rows["samples"]):
                self.assertEqual(s["index"], j)
                taken = [(k, z) for k, z in contacts[j] if k < frame["completed_action_count"]]
                ideal_idx, ideal_z = min(taken, key=lambda item: (item[1], item[0])) if taken else (None, D(0))
                any_idx = taken[0][0] if taken else None
                self.assertEqual(s["first_contact_action_index"], any_idx)
                self.assertEqual(s["status"], "lowered" if ideal_z < 0 else "contact_only" if taken else "unreached")
                last = s["last_lowering_action_index"]
                observed = D.from_float(s["z_mm"])
                # On the actual binary coordinates the conservative result is
                # within tiny root/rounding error and not below the nominal ideal.
                self.assertGreaterEqual(observed + D("1e-28"), ideal_z)
                self.assertLessEqual(observed-ideal_z, D("1e-9"))
                if ideal_z < 0:
                    event_depth = dict(taken)[last]
                    self.assertLessEqual(event_depth - ideal_z, D("1e-9"))
                    if sum(abs(z-ideal_z) < D("1e-12") for _, z in taken) == 1:
                        self.assertEqual(last, ideal_idx)
                    used_lowering.add(last)
                else:
                    self.assertIsNone(last)
                cites.update(k for k in (any_idx, last) if k is not None)
            self.assertEqual([m["index"] for m in rows["cited_actions"]], sorted(cites))
            for cite in rows["cited_actions"]:
                index = cite["index"]
                actual = frozen.steps[index]
                self.assertIn(actual.line.motion, ("approach", "cut"))
                self.assertEqual({k: v for k,v in cite.items() if k != "source_s19_action_index"},
                                 actual.report(index, path.grid_id, path.boundary_id))
                stage = next(stage for stage in frozen.preview.stages if stage.stage.stage_id == cite["stage_id"])
                layer = stage.layers[cite["layer_index"]]
                self.assertEqual(by_layer[layer.first_step_index], layer)
                lead = layer.step_count-len(path.steps)
                self.assertIn(lead, (0, 1))
                original_index = index-layer.first_step_index-lead
                self.assertEqual(cite["source_s19_action_index"], original_index)
                base = path.steps[original_index]
                self.assertEqual((base.motion, base.row_index, base.span_index),
                                 (actual.line.motion, actual.line.row_index, actual.line.span_index))
                self.assertEqual((base.start_mm[:2], base.end_mm[:2]),
                                 (actual.line.start_mm[:2], actual.line.end_mm[:2]))
                if cite["stage_kind"] == "finish":
                    self.assertEqual((base.start_mm, base.end_mm), (actual.line.start_mm, actual.line.end_mm))
            if i == len(frames)-1:
                self.assertTrue(any(m["source_s19_action_index"] is not None for m in rows["cited_actions"]))
                self.assertEqual(rows["samples"][-1]["status"], "unreached")
        self.assertGreater(len(used_lowering), 1)
        self.assertTrue(any(frozen.steps[j].line.start_mm[2] != frozen.steps[j].line.end_mm[2]
                            and frozen.steps[j].line.motion == "cut" for j in used_lowering))

    def test_registered_gray_import_native_reopen_summit_neighbours_near_and_far_true_layers(self):
        histories = []
        for shift in ((0.,0.), _FAR):
            with self.subTest(shift=shift):
                self.c = Commands()
                native, imported, _ = self.fixture(shift=shift)
                frozen = self.c._read_saved_relief_snapshot(native["operation_id"], **self.c.guard())
                left, low, right, top = native["setup"]["bounds_work_mm"]
                points = [[4., 1.], [4., .375], [5.75, 2.5], [left, low], [right, top], self.virtual_exclusive(frozen)]
                request = self.request(native, points)
                before = self.state()
                checked = self.call(_INSPECT, request)
                self.assertEqual(checked, self.c.inspect_relief_playback_explicit_points(**request))
                self.assertEqual((checked["scope"], checked["operation_id"], checked["grid_id"]),
                                 (relief_playback.EXPLICIT_SCOPE, native["operation_id"], imported["id"]))
                self.assertEqual((checked["source_plan_hash"], checked["preview_plan_hash"]),
                                 (native["plan_hash"], native["preview_plan_hash"]))
                self.assertEqual(checked["stock_basis"], "cumulative_same_tool_from_stock_top")
                self.assertEqual(checked["work_frame"], native["setup"]["frame"])
                self.assertTrue(all(checked[k] is False for k in ("coverage_verified", "physical_verified",
                                                                 "machine_ready", "writes_files")))
                self.assertEqual(checked["stages"], native["stages"])
                self.assertEqual(checked["frame_count"], 1+sum(stage["layer_count"] for stage in native["stages"]))
                self.assertGreater(checked["frame_count"], 3)
                self.assertEqual(checked["frames"][0]["min_z_mm"], 0.)
                self.assertEqual(checked["frames"][-1]["stage_kind"], "finish")
                self.assertEqual(checked["frames"][-1]["last_action_index"], native["step_count"]-1)
                self.assertEqual(checked["candidate_checks"], len(points)*sum(
                    s.line.motion in ("approach", "cut") for s in frozen.steps))
                self.assertTrue(any(stage["kind"] == "rough" and stage["layer_count"] > 2 for stage in checked["stages"]))
                self.verify_pages(frozen, request, checked)
                read = request | {"frame_index": checked["frame_count"]-1, "playback_hash": checked["playback_hash"]}
                final = self.call(_READ, read)
                self.assertTrue(final["samples"][0]["z_mm"] > final["samples"][2]["z_mm"], "authored summit vs side")
                self.assertEqual(final["samples"][0]["first_contact_action_index"],
                                 self.call(_READ, read | {"frame_index": 1})["samples"][0]["first_contact_action_index"])
                first = self.call(_READ, read | {"offset": 0, "limit": 2})
                second = self.call(_READ, read | {"offset": first["next_offset"]})
                self.assertEqual(first["samples"]+second["samples"], final["samples"])

                old = self.mcp("inspect_relief_playback", operation_id=native["operation_id"], spec=_SPACING)
                self.assertEqual(old["scope"], relief_playback.SCOPE)
                self.assertNotEqual(old["playback_hash"], checked["playback_hash"])
                self.assertEqual(old, self.c.inspect_relief_playback(native["operation_id"], _SPACING, **self.c.guard()))
                self.assertNotIn("points_work_mm", old["sampling"])
                old_page = self.mcp("read_relief_playback_frame", operation_id=native["operation_id"], spec=_SPACING,
                                    frame_index=0, playback_hash=old["playback_hash"], limit=100)
                self.assertTrue(all(p["xy_mm"] != points[0] for p in old_page["samples"]))
                self.reject(_READ, read | {"playback_hash": old["playback_hash"]}, "PREVIEW_MISMATCH")
                self.assertEqual(before, self.state())
                histories.append([item["z_mm"] for item in final["samples"]])
        for near, far in zip(*histories, strict=True):
            self.assertAlmostEqual(near, far, delta=1e-9)

    def test_rough_only_and_finish_only_declarations_keep_initial_stock_and_no_fake_layers(self):
        for kinds, disabled in ((("rough",), True), (("finish",), False)):
            with self.subTest(kinds=kinds, disabled=disabled):
                self.c = Commands()
                native, _, _ = self.fixture(modes=kinds, keep_disabled=disabled)
                request = self.request(native, [[4., 1.]])
                report = self.call(_INSPECT, request)
                self.assertEqual(report["stages"], native["stages"])
                self.assertEqual({frame["stage_kind"] for frame in report["frames"][1:]}, set(kinds))
                if disabled:
                    unused = next(s for s in report["stages"] if not s["enabled"])
                    self.assertEqual(unused["layers"], [])
                self.assertEqual(report["frames"][0]["unreached_count"], 1)
                self.assertEqual(report["frames"][0]["min_z_mm"], 0.)
                self.assertEqual(report["frames"][-1]["lowered_count"], 1)

    def test_bad_tail_and_overlay_source_never_return_first_frame_and_virtual_never_contributes(self):
        native, _, _ = self.fixture()
        request = self.request(native, [[4., 1.]])
        expected = self.call(_INSPECT, request)
        first = request | {"frame_index": 0, "playback_hash": expected["playback_hash"]}
        current = self.c
        compute = current._read_saved_relief_snapshot

        def corrupt_end(*args, **kwargs):
            saved = compute(*args, **kwargs)
            last = saved.steps[-1]
            altered = replace(last, line=replace(last.line, motion="connect"))
            return replace(saved, preview=replace(saved.preview, steps=(*saved.steps[:-1], altered)))

        with (patch.object(current, "_read_saved_relief_snapshot", side_effect=corrupt_end),
              patch.object(relief_playback, "_explicit_frames", side_effect=AssertionError("verify before frame zero"))):
            err = self.reject(_READ, first, "INVALID_RELIEF_PLAYBACK_PATH")
            self.assertIn(str(native["step_count"]-1), err["message"])
            self.assertIn("final-surface", err["message"])

        def corrupt_claim(*args, **kwargs):
            saved = compute(*args, **kwargs)
            last = saved.steps[-1]
            altered = replace(last, nominal_engaged_drop_upper_mm=.25)
            return replace(saved, preview=replace(saved.preview, steps=(*saved.steps[:-1], altered)))

        with (patch.object(current, "_read_saved_relief_snapshot", side_effect=corrupt_claim),
              patch.object(relief_playback, "_explicit_frames", side_effect=AssertionError("no unverified model"))):
            self.reject(_READ, first, "PREVIEW_MISMATCH")

        def forged_source(*args, **kwargs):
            saved = compute(*args, **kwargs)
            src = saved.preview.source
            return replace(saved, preview=replace(saved.preview, source=replace(src, steps=src.steps[:-1])))

        with patch.object(current, "_read_saved_relief_snapshot", side_effect=forged_source):
            self.reject(_INSPECT, request, "PREVIEW_MISMATCH")
        before_files = self.state()[-1]
        render = relief_playback.ExplicitPlaybackSnapshot.page

        def reentrant(s, *args):
            result = render(s, *args)
            current.create_line((0., 0.), (1., 1.), **current.guard())
            return result

        with patch.object(relief_playback.ExplicitPlaybackSnapshot, "page", reentrant):
            self.assertEqual(self.call(_READ, first, error=True)["code"], "STALE_DOCUMENT")
        self.assertEqual(self.state()[-1], before_files)

    def test_exact_domain_budget_stale_and_strict_type_or_token_do_not_mix(self):
        native, grid, _ = self.fixture()
        request = self.request(native, [[4., 1.]])
        checked = self.call(_INSPECT, request)
        read = request | {"frame_index": 0, "playback_hash": checked["playback_hash"]}
        left, low, right, top = native["setup"]["bounds_work_mm"]
        self.assertEqual(self.call(_INSPECT, self.request(native, [[left, top], [right, low]]))["sampling"]["point_count"], 2)
        for point in ([nextafter(left, -inf),low], [nextafter(right, inf),top], [left,nextafter(low,-inf)],
                      [right,nextafter(top,inf)], [2**53+1,0]):
            self.reject(_INSPECT, self.request(native, [point]), "INVALID_ARGUMENT")
        self.reject(_INSPECT, self.request(native, [[0.,0.],[-0.,0.]]), "INVALID_ARGUMENT")
        for spec in ({"sample_spacing_mm":[1.,1.]}, {"points_work_mm":[[True,0.]]}, {"points_work_mm":[]},
                     {"points_work_mm":[[0.,0.]]*65}, {"points_work_mm":[[0.,0.]], "path":"not part of the tool"}):
            with self.assertRaises(ToolError):
                self.call(_INSPECT, request | {"spec": spec})
        self.reject(_INSPECT, request | {"source_plan_hash": native["preview_plan_hash"]}, "PREVIEW_MISMATCH")
        self.reject(_READ, read | {"spec":{"points_work_mm":[[nextafter(4., inf),1.]]}}, "PREVIEW_MISMATCH")
        self.reject(_READ, read | {"offset":2}, "INVALID_ARGUMENT")
        self.reject(_READ, read | {"frame_index":checked["frame_count"]}, "INVALID_ARGUMENT")
        with patch.object(relief_playback, "MAX_POINT_TESTS", 0):
            self.reject(_READ, read, "RELIEF_PLAYBACK_LIMIT")
        self.mcp("cam_set_enabled", operation_id=native["operation_id"], enabled=False)
        self.reject(_INSPECT, request | self.c.guard(), "DISABLED_OPERATION")
        self.mcp("cam_set_enabled", operation_id=native["operation_id"], enabled=True)
        self.reject(_READ, read, "STALE_DOCUMENT")
        d = {"grid_id":grid["id"], "region":[1,1,2,2], "operation":"add", "amount_mm": .125}
        preview = self.mcp("edit_height_grid", **d)
        self.mcp("edit_height_grid", **d, preview=False, plan_hash=preview["plan_hash"])
        self.reject(_INSPECT, request | self.c.guard(), "STALE_OPERATION")
        line = self.mcp("create_line", start_mm=[3.,5.], end_mm=[4.,6.])["entity_id"]
        planar = configured(self.c, [line], BASE | {"depth_mm":1.}, "not-relief")
        self.reject(_INSPECT, request | self.c.guard() | {"operation_id":planar}, "UNSUPPORTED_OPERATION_TYPE")

    def test_reopened_l_keepout_and_two_tool_entries_are_not_ordinary_rectangular_operands(self):
        grid, setup, keepout, _ = keepout_grid(inside_high=False)
        self.install(grid)
        settings = keepout_process(setup)
        cases = (
            ("l_boundary", settings, {"corner_cutout_work_mm": [9.875, 7.75, *setup["bounds_work_mm"][2:]]},
             {"sample_spacing_mm": [2.5, 2.5]}),
            ("rectangular_keepout", settings, {"keepout_work_mm": keepout},
             {"points_work_mm": [[0., 0.]]}),
            ("two_tools", two_tools(setup), {"phase": "rough"}, {"points_work_mm": [[0., 0.]]}),
        )
        stored = []
        for suffix, spec, boundary, own_points in cases:
            args = {"grid_id":grid.id, "spec":spec, **boundary}
            preview = self.mcp(f"preview_relief_process_{suffix}", **args, limit=1)
            if suffix == "two_tools":
                del args["phase"]
            made = self.mcp(f"cam_commit_relief_process_{suffix}", **args, plan_hash=preview["plan_hash"],
                            request_id=f"separate-{suffix}")
            stored.append((suffix,made["operation_id"],own_points))
        path = "不同浮雕类别.cad.json"
        self.mcp("save_project_as", path=path)
        self.mcp("open_project", path=path)
        for suffix, oid, own_points in stored:
            with self.subTest(suffix=suffix):
                own = self.mcp(f"inspect_relief_playback_{suffix}", operation_id=oid, spec=own_points)
                self.assertNotEqual(own["scope"], relief_playback.EXPLICIT_SCOPE)
                query = self.c.guard() | {"operation_id":oid, "spec":{"points_work_mm":[[0.,0.]]},
                                          "source_plan_hash":own["source_plan_hash"]}
                self.reject(_INSPECT, query, "UNSUPPORTED_OPERATION_TYPE")
                self.reject(_READ, query | {"frame_index":0,"playback_hash":own["playback_hash"]},
                            "UNSUPPORTED_OPERATION_TYPE")


if __name__ == "__main__":
    unittest.main()
