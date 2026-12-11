from pathlib import Path
import json
import tempfile
import unittest

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.storage import read_project
from engraving.cam_cli import main

SPEC = dict(mode="closed_profile", tool_diameter_mm=4, depth_mm=2.5, max_stepdown_mm=1,
            safety_z_mm=5, stock_bounds_mm=[-5, -5, 105, 65])


def plate(commands):
    outline = commands.create_polyline([(0, 0), (100, 0), (100, 60), (0, 60)], True,
                                       **commands.guard())["entity_id"]
    holes = [commands.create_circle(xy, 5, **commands.guard())["entity_id"]
             for xy in ((15, 15), (85, 15), (15, 45), (85, 45))]
    return outline, holes


class CamTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def test_plate_geometry_depth_order_and_motion(self):
        c = self.commands
        outline, holes = plate(c)
        before = c.get_document()
        report = c.cam_preview([outline, *holes], SPEC, **c.guard())
        self.assertEqual(c.get_document(), before)
        self.assertEqual([level["z_mm"] for level in report["levels"]], [-1, -2, -2.5])
        for level in report["levels"]:
            self.assertEqual([p["entity_id"] for p in level["paths"]], [*holes, outline])
            self.assertEqual([p["centerline"]["radius"] for p in level["paths"][:-1]], [3] * 4)
            b = level["paths"][-1]["bounds_mm"]
            self.assertEqual([b[k] for k in ("min_x", "min_y", "max_x", "max_y")], [-2, -2, 102, 62])
            for p in level["paths"]:
                for motion in p["motions"]:
                    if motion["kind"] == "travel":
                        self.assertEqual(motion["from_mm"][2], 5)
                        self.assertEqual(motion["to_mm"][2], 5)

    def test_invalid_geometry_refuses_without_write(self):
        c = self.commands
        outer, _ = plate(c)
        line = c.create_line((0, 0), (1, 2), **c.guard())["entity_id"]
        bow = c.create_polyline([(0, 0), (10, 10), (0, 10), (10, 0)], True,
                                **c.guard())["entity_id"]
        tangent = c.create_circle((0, 10), 3, **c.guard())["entity_id"]
        minute = c.create_circle((15, 15), 1.5, **c.guard())["entity_id"]
        duplicate = c.create_polyline([(0, 0), (100, 0), (100, 60), (0, 60)], True,
                                      **c.guard())["entity_id"]
        before = c.get_document()
        for ids, spec, code in (
            ([line], SPEC, "OPEN_CONTOUR"),
            ([bow], SPEC, "SELF_INTERSECTION"),
            ([outer, tangent], SPEC, "AMBIGUOUS_NESTING"),
            ([outer, minute], SPEC, "OFFSET_COLLAPSE"),
            ([outer, duplicate], SPEC, "DUPLICATE_EDGE"),
            ([outer, outer], SPEC, "INVALID_ARGUMENT"),
            ([outer], {**SPEC, "safety_z_mm": 0}, "INVALID_SAFE_Z"),
            ([outer], {**SPEC, "stock_bounds_mm": [0, 0, 100, 60]}, "OUT_OF_BOUNDS"),
        ):
            with self.subTest(code=code), self.assertRaises(WorkbenchError) as captured:
                c.cam_preview(ids, spec, **c.guard())
            self.assertEqual(captured.exception.code, code)
            self.assertEqual(c.get_document(), before)

    def test_explicit_compensation(self):
        c = self.commands
        circle = c.create_circle((30, 30), 5, **c.guard())["entity_id"]
        for mode, radius in [("inside", 3), ("outside", 7), ("none", 5)]:
            report = c.cam_preview([circle], {**SPEC, "compensation": mode}, **c.guard())
            self.assertEqual(report["levels"][0]["paths"][0]["centerline"]["radius"], radius)

    def test_open_line_and_origin(self):
        c = self.commands
        id_ = c.create_line((10, 10), (12, 13), **c.guard())["entity_id"]
        spec = {**SPEC, "mode": "on_line", "work_origin_mm": [10, 10]}
        result = c.cam_preview([id_], spec, **c.guard())["levels"][0]["paths"][0]
        self.assertEqual(result["centerline"]["start"], [0.0, 0.0])
        self.assertEqual(result["centerline"]["end"], [2.0, 3.0])
        self.assertFalse(result["closed"])

    def test_work_origin_rejects_collapsed_paths_without_editing(self):
        c = self.commands
        line = c.create_line((0, 0), (0.00001, 0), **c.guard())["entity_id"]
        polyline = c.create_polyline([(0, 0), (0.00001, 0), (1, 1)], False,
                                     **c.guard())["entity_id"]
        circle = c.create_circle((0, 0), 0.00001, **c.guard())["entity_id"]
        spec = {**SPEC, "work_origin_mm": [1e12, 1e12], "compensation": "none",
                "stock_bounds_mm": [-1e12 - 2, -1e12 - 2, -1e12 + 2, -1e12 + 2]}
        before = c.get_document()
        for entity, mode in ((line, "on_line"), (polyline, "on_line"), (circle, "closed_profile")):
            with self.subTest(entity=entity):
                with self.assertRaises(WorkbenchError) as captured:
                    c.cam_preview([entity], {**spec, "mode": mode}, **c.guard())
                self.assertEqual(captured.exception.code, "DEGENERATE_GEOMETRY")
                self.assertEqual(c.get_document(), before)

    def test_work_origin_rejects_arc_flattened_along_one_axis(self):
        c = self.commands
        circle = c.create_circle((0, 0), 0.00001, **c.guard())["entity_id"]
        bulge_arc = c.create_polyline([(0, 0, 0.00001), (2, 0)], False, **c.guard())["entity_id"]
        line = c.create_line((0, 0), (2, 0), **c.guard())["entity_id"]
        spec = {**SPEC, "work_origin_mm": [0, 1e12], "compensation": "none",
                "stock_bounds_mm": [-2, -1e12 - 2, 4, -1e12 + 2]}
        before = c.get_document()
        for entity, mode in ((circle, "closed_profile"), (bulge_arc, "on_line")):
            with self.subTest(mode=mode):
                with self.assertRaises(WorkbenchError) as captured:
                    c.cam_preview([entity], {**spec, "mode": mode}, **c.guard())
                self.assertEqual(captured.exception.code, "DEGENERATE_GEOMETRY")
                self.assertEqual(c.get_document(), before)
        preview = c.cam_preview([line], {**spec, "mode": "on_line"}, **c.guard())
        self.assertEqual(preview["levels"][0]["paths"][0]["centerline"]["end"], [2, -1e12])

    def test_work_origin_rejects_unrepresentable_coordinates(self):
        c = self.commands
        entity = c.create_line((1e308, 0), (1e308, 2), **c.guard())["entity_id"]
        spec = {**SPEC, "mode": "on_line", "work_origin_mm": [-1e308, 0]}
        before = c.get_document()
        with self.assertRaises(WorkbenchError) as captured:
            c.cam_preview([entity], spec, **c.guard())
        self.assertEqual(captured.exception.code, "DEGENERATE_GEOMETRY")
        self.assertEqual(c.get_document(), before)

    def test_full_turn_dxf_arc_uses_its_start_for_approach_and_retract(self):
        import ezdxf

        c = self.commands
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "full-turn.dxf")
            drawing = ezdxf.new("R12")
            drawing.modelspace().add_arc((0, 0), 5, 90, 450)
            drawing.saveas(source)
            c.import_dxf(source, source_unit="mm", **c.guard())
        entity = c.document.drawing.entities[0].id
        spec = {**SPEC, "compensation": "none", "stock_bounds_mm": [-10, -10, 10, 10]}
        preview = c.cam_preview([entity], spec, **c.guard())
        for level in preview["levels"]:
            path = level["paths"][0]
            self.assertEqual(path["centerline"], {"type": "ARC", "center": [0, 0], "radius": 5,
                                                  "start_angle": 90, "end_angle": 450})
            approach, _, retract = path["motions"]
            self.assertEqual((approach["kind"], retract["kind"]), ("approach", "retract"))
            for xy in (approach["to_mm"][:2], retract["from_mm"][:2]):
                self.assertAlmostEqual(xy[0], 0)
                self.assertAlmostEqual(xy[1], 5)

    def test_full_turn_noncardinal_start_matches_offline_audit_and_readback(self):
        import ezdxf
        from math import cos, radians, sin

        c = self.commands
        angle = 37.3
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "full-audit.dxf")
            drawing = ezdxf.new("R12")
            drawing.modelspace().add_arc((0, 0), 5, angle, angle + 360)
            drawing.saveas(source)
            c.import_dxf(source, source_unit="mm", **c.guard())
            eid, = [e.id for e in c.document.drawing.entities]
            spec = {**SPEC, "compensation": "none", "stock_bounds_mm": [-10, -10, 10, 10]}
            args = dict(entity_ids=[eid], spec=spec, **c.guard())
            preview = c.cam_preview(**args)
            audit = c.cam_audit(**args, plan_hash=preview["plan_hash"], level_index=0, path_index=0)
            approach, first, second, retract = audit["rows"]
            self.assertEqual((first["geometry"], second["geometry"]), ("arc", "arc"))
            self.assertEqual((first["sweep_deg"], second["sweep_deg"]), (180, 180))
            self.assertEqual(approach["end_mm"], first["start_mm"])
            self.assertEqual(first["end_mm"], second["start_mm"])
            self.assertEqual(second["end_mm"], retract["start_mm"])
            self.assertEqual(retract["start_mm"], first["start_mm"])
            self.assertAlmostEqual(first["start_mm"][0], 5*cos(radians(angle)))
            self.assertAlmostEqual(first["start_mm"][1], 5*sin(radians(angle)))
            path = Path(tmp, "full-turn.cam-audit.json")
            receipt = c.cam_export_audit_json(path, **args, plan_hash=preview["plan_hash"])
            reread = c.cam_verify_audit_json(path, expected_sha256=receipt["sha256"])
            self.assertTrue(reread["sha256_matches"])

    def test_revision_replay_undo_and_project_reopen(self):
        c = self.commands
        outer, holes = plate(c)
        ids = [outer, *holes]
        guard = c.guard()
        preview = c.cam_preview(ids, SPEC, **guard)
        args = dict(**guard, plan_hash=preview["plan_hash"], request_id="plate-preview-01")
        wrong = args | {"plan_hash": "0" * 64}
        with self.assertRaises(WorkbenchError) as captured:
            c.cam_commit(ids, SPEC, **wrong)
        self.assertEqual(captured.exception.code, "PREVIEW_MISMATCH")
        committed = c.cam_commit(ids, SPEC, **args)
        self.assertFalse(committed["replayed"])
        again = c.cam_commit(ids, SPEC, **args)
        self.assertTrue(again["replayed"])
        self.assertEqual(again["operation_id"], committed["operation_id"])
        with self.assertRaises(WorkbenchError) as captured:
            c.cam_commit(ids, {**SPEC, "depth_mm": 3}, **args)
        self.assertEqual(captured.exception.code, "REQUEST_CONFLICT")
        self.assertEqual(c.document.revision, guard["expected_revision"] + 1)
        c.undo(**c.guard())
        self.assertFalse(c.cam_list(c.document.id)["operations"])
        c.redo(**c.guard())
        self.assertFalse(c.cam_list(c.document.id)["operations"][0]["stale"])
        c.move_entities([holes[0]], (0.5, 0), **c.guard())
        self.assertTrue(c.cam_list(c.document.id)["operations"][0]["stale"])
        self.assertIsNone(c.cam_get(c.document.id, committed["operation_id"])["preview"])
        c.undo(**c.guard())
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp, "plate.cad.json")
            c.save_project_as(target, **c.guard())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["schema_version"], 3)
            self.assertEqual(read_project(target), c.document.drawing)
            new = Commands()
            new.open_project(target, **new.guard())
            saved = new.cam_get(new.document.id, committed["operation_id"])["preview"]
            self.assertEqual(saved["levels"], preview["levels"])
        with self.assertRaises(WorkbenchError) as captured:
            c.cam_commit(ids, SPEC, **{**args, "request_id": "other"})
        self.assertEqual(captured.exception.code, "STALE_DOCUMENT")

    def test_mcp_schema_dispatches_the_same_preview(self):
        import asyncio
        from unittest.mock import patch
        from engraving.mcp_bridge import make_server

        c = self.commands
        outline, holes = plate(c)
        ids = [outline, *holes]
        path = Path.cwd()

        async def exercise():
            with patch("engraving.mcp_bridge.request_tool",
                       side_effect=lambda ws, command, args: {
                           "ok": True, "result": c.call_local(command, args, ws),
                       }):
                server = make_server(path)
                reply = await server.call_tool("cam_preview", {"entity_ids": ids, "spec": SPEC, **c.guard()})
                self.assertEqual(json.loads(json.dumps(reply.structured_content["result"])),
                                 json.loads(json.dumps(c.cam_preview(ids, SPEC, **c.guard()))))

        asyncio.run(exercise())

    def test_cli_works_without_window_from_dxf(self):
        from contextlib import redirect_stdout
        from io import StringIO
        c = self.commands
        plate(c)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            c.export_dxf(path / "part.dxf", **c.guard())
            (path / "settings.json").write_text(json.dumps(SPEC))
            result = StringIO()
            with redirect_stdout(result):
                self.assertEqual(main(["--workspace", tmp, "--drawing", "part.dxf", "--settings",
                                       "settings.json", "--source-unit", "mm", "--all-entities"]), 0)
            self.assertEqual([x["z_mm"] for x in json.loads(result.getvalue())["levels"]], [-1, -2, -2.5])
            self.assertEqual({p.name for p in path.iterdir()}, {"part.dxf", "settings.json"})
