"""Same-layer dual-panel DXF must not let an ignored source enter general S17."""

import unittest
from unittest.mock import patch

import ezdxf

from engraving import cam
from engraving.document import WorkbenchError
from engraving.toolpath_model import parse_toolpath
from test_s13_machining_setup import declare
import test_s11_join_role_handoff as shared

_TOOL = "preview_design_toolpath"


class S17R12IgnoredSourcesTests(unittest.TestCase):
    Project = shared.S11JoinRoleHandoffTests
    setUp, tool, state = Project.setUp, Project.tool, Project.state
    assign, save_open = Project.assign, Project.save_open

    def fixture(self, far=False):
        origin = (501355.125, -452452.375) if far else (8.25, -4.5)
        x, y = origin
        sign = -1 if far else 1
        path = self.workspace / "two-panels.dxf"
        design = ezdxf.new("R12")
        for name in ("trace", "border"):
            design.layers.new(name)
        model = design.modelspace()
        # Both panels share ordinary layer names. Neither drawing order nor
        # geometry can stand in for the user's explicit identification.
        for delta in ((28., 0.) if far else (0., 28.)):
            def at(u, v):
                return x+sign*(delta+u), y+v
            model.add_line(at(2., 3.), at(7., 3.), dxfattribs={"layer": "trace"})
            model.add_arc(at(12., 7.), 2., 0., 180., dxfattribs={"layer": "trace"})
            model.add_polyline2d([at(0., 0.), at(17., 0.), at(17., 12.), at(0., 12.)],
                                 close=True, dxfattribs={"layer": "border"})
        design.saveas(path)
        self.assertEqual(self.tool("preflight_dxf", {"path": path.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        imported = self.tool("import_dxf", {"path": path.name, "source_unit": "mm", "preserve_layer_state": True,
                                          **self.c.guard()})
        self.assertEqual(imported["entity_count"], 6)
        rows = self.tool("list_entities", self.c.guard())["entities"]
        self.assertEqual([(row["type"], row["layer"]) for row in rows],
                         [("LINE", "trace"), ("ARC", "trace"), ("POLYLINE", "border")]*2)
        panels = [[row["id"] for row in rows[i:i+3]] for i in (0, 3)]
        if far:
            panels.reverse()
        (line, arc, frame), (other_line, note, other_frame) = panels
        self.assign({line: "on_line", frame: "outline", other_line: "on_line", note: "ignore", other_frame: "ignore"})
        before = self.c.document.drawing
        self.assertEqual(self.save_open("archived.cad.json")["schema_version"], 7)
        self.assertEqual(self.c.document.drawing, before)
        roles = {row["entity_id"]: row["role"] for row in self.tool("list_contour_roles", self.c.guard())["roles"]}
        self.assertNotIn(arc, roles)  # Unassigned but explicitly selected below; remains valid.
        self.assertEqual((roles[note], roles[other_frame]), ("ignore", "ignore"))
        self.c.select_entities([other_line, note, other_frame])
        geometry = dict(mode="on_line", work_origin_mm=list(origin), stock_bounds_mm=[-54., -4., 54., 18.],
                        tool_diameter_mm=1.25, depth_mm=1.375, max_stepdown_mm=.75, safety_z_mm=3.125)
        return line, arc, frame, other_line, note, other_frame, geometry, sign

    def args(self, ids, spec, intent="trace"):
        return dict(entity_ids=ids, spec=spec, setup=declare(cam.parameters(spec)), intent=intent, **self.c.guard())

    def read(self, args):
        cursor = first = self.tool(_TOOL, args | {"limit": 2})
        self.assertEqual(first, self.c.preview_design_toolpath(**(args | {"limit": 2})))
        rows = list(cursor["steps"])
        while cursor["next_offset"] is not None:
            cursor = self.tool(_TOOL, args | {"limit": 3, "offset": cursor["next_offset"],
                                            "model_hash": first["model_hash"]})
            self.assertEqual(cursor["source"], first["source"])
            rows.extend(cursor["steps"])
        self.assertEqual([row["index"] for row in rows], list(range(first["step_count"])))
        model = parse_toolpath({
            "schema_version": first["schema_version"], "scope": first["model_scope"], "units": "mm",
            "operations": [{**{key: first[key] for key in ("operation_id", "tool", "frame", "source")},
                            "steps": [{k: v for k, v in row.items() if k != "index"} for row in rows]}]})
        self.assertEqual(len(model.operations[0].steps), first["step_count"])
        return first, [row for row in rows if row["motion"] == "cut"]

    def blocked(self, excluded, args):
        before = self.state()
        with patch("engraving.commands.cam.preview", side_effect=AssertionError("excluded source reached geometry")):
            error = self.tool(_TOOL, args, error=True)
            with self.assertRaises(WorkbenchError) as direct:
                self.c.preview_design_toolpath(**args)
        self.assertEqual((error["code"], direct.exception.code), ("ROLE_CONFLICT", "ROLE_CONFLICT"))
        self.assertIn(excluded, error["message"])
        self.assertIn("忽略", error["message"])
        for key in ("model_hash", "steps", "next_offset"):
            self.assertNotIn(key, error)
        self.assertEqual(before, self.state())

    def test_same_layer_dual_panel_roles_apply_to_whole_trace_or_profile_after_reopen(self):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                line, arc, frame, other_line, note, other_frame, spec, sign = self.fixture(far)
                before = self.state()
                outline = spec | {"mode": "closed_profile", "compensation": "inside"}
                first, cuts = self.read(self.args([line, arc], spec))
                self.assertEqual(first["source"]["entity_ids"], [line, arc])
                self.assertEqual([row["entity_id"] for row in cuts], [line, arc, line, arc])
                self.assertEqual([row["center_mm"] for row in cuts if row["type"] == "arc"],
                                 [[sign*12., 7., -.75], [sign*12., 7., -1.375]])
                self.assertEqual({row["sweep_deg"] for row in cuts if row["type"] == "arc"}, {180.})
                profile, cuts = self.read(self.args([frame], outline, "profile"))
                self.assertEqual(profile["source"]["entity_ids"], [frame])
                self.assertEqual({row["entity_id"] for row in cuts}, {frame})
                for a, b, *_ in (row["start_mm"] for row in cuts):
                    self.assertTrue(0. < sign*a < 17. and 0. < b < 12.)
                self.assertEqual(before, self.state())
                for ids in ([note], [line, note], [note, line]):
                    self.blocked(note, self.args(ids, spec))
                for ids in ([other_frame], [frame, other_frame], [other_frame, frame]):
                    self.blocked(other_frame, self.args(ids, outline, "profile"))
                self.blocked(other_frame, self.args([other_frame], outline | {"depth_mm": 9.5}, "through_cut"))
                # Selecting the legitimately assigned other panel line is allowed;
                # not implicitly keeping an entire panel out based on proximity.
                result, cuts = self.read(self.args([other_line], spec))
                self.assertEqual(result["source"]["entity_ids"], [other_line])
                self.assertEqual({row["entity_id"] for row in cuts}, {other_line})

    def test_role_change_blocks_old_pages_and_clear_requires_a_fresh_explicit_read(self):
        line, _, _, _, note, other_frame, spec, sign = self.fixture()
        self.assign({note: None})
        initial, cuts = self.read(self.args([line, note], spec))
        self.assertEqual(initial["source"]["entity_ids"], [line, note])
        self.assertEqual({row["entity_id"] for row in cuts}, {line, note})
        old = self.args([line, note], spec) | {"offset": initial["next_offset"], "model_hash": initial["model_hash"]}
        self.assign({note: "ignore"})
        self.assertEqual(self.tool(_TOOL, old, error=True)["code"], "STALE_DOCUMENT")
        self.blocked(note, old | self.c.guard())
        self.save_open("again-ignored.cad.json")
        self.blocked(note, old | self.c.guard())
        self.assign({note: None})
        result = self.tool(_TOOL, old | self.c.guard(), error=True)
        self.assertEqual(result["code"], "PREVIEW_MISMATCH")
        self.assertNotIn("steps", result)
        first, cuts = self.read(self.args([line, note], spec))
        self.assertEqual(first["source"]["entity_ids"], [line, note])
        self.assertNotEqual(first["model_hash"], initial["model_hash"])
        self.assertEqual([row["center_mm"] for row in cuts if row["type"] == "arc"],
                         [[sign*40., 7., -.75], [sign*40., 7., -1.375]])
        outline = spec | {"mode": "closed_profile", "compensation": "inside"}
        self.blocked(other_frame, self.args([other_frame], outline, "profile"))
