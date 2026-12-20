"""Single-island archive: exact preview pairing and independent offline checking."""

import asyncio
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam_audit_verify
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
import test_circle_island_audit
from test_circle_island_audit import BORDER, DEPTHS, ROWS, SPEC
from test_mixed_wood_sample_roundtrip import guard


async def exercise_circle_island_archive(test, request, workspace):
    async def ok(name, **params):
        reply = await request(name, **params)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refuses(code, name, **params):
        reply = await request(name, **params)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    async def current():
        return guard(await ok("get_document"))

    existing = {p.name for p in workspace.iterdir()}
    border = await ok("create_polyline", vertices_mm=BORDER, closed=True, **await current())
    circle = await ok("create_circle", center_mm=[30, 20], radius_mm=6, **await current())
    extra = await ok("create_circle", center_mm=[47, 20], radius_mm=4, **await current())
    ids = [item["entity_id"] for item in (circle, border, extra)]
    source = workspace / "rectangle-island.cad.json"
    await ok("save_project_as", path=source.name, **await current())
    original = source.read_bytes()
    doc = await ok("get_document")
    args = {"entity_ids": ids[:2], "spec": SPEC, **guard(doc)}
    plan = await ok("cam_preview", **args)
    bound = args | {"plan_hash": plan["plan_hash"]}
    archive = workspace / "rectangle-island.cam-audit.json"
    receipt = await ok("cam_export_audit_json", output_path=archive.name, **bound)

    raw = archive.read_bytes()
    report = json.loads(raw)
    digest = sha256(raw).hexdigest()
    test.assertEqual((receipt["sha256"], receipt["bytes_written"], receipt["plan_hash"], receipt["row_count"]),
                     (digest, len(raw), plan["plan_hash"], 215))
    test.assertEqual((report["schema_version"], report["mode"], report["work_origin_mm"]),
                     (2, "pocket_raster", [10, 5]))
    test.assertEqual(report["circle_island_setup"],
                     {"boundary_entity_id": ids[1], "island_entity_id": ids[0],
                      "boundary_drawing_bounds_mm": [0, 0, 60, 40], "island_center_drawing_mm": [30, 20],
                      "island_radius_mm": 6, "tool_diameter_mm": 4, "stepover_mm": 3,
                      "stock_bounds_mm": [-15, -10, 55, 40], "safety_z_mm": 6})
    test.assertEqual([layer["z_mm"] for layer in report["levels"]], DEPTHS)
    for i, level in enumerate(report["levels"]):
        test.assertEqual([p["scan_row"] for p in level["paths"]], ROWS)
        for j, path in enumerate(level["paths"]):
            opts = {"level_index": i, "path_index": j}
            page = await ok("cam_audit", **bound, **opts, limit=2 if j == 9 else 32)
            first = page["rows"]
            if page["next_offset"] is not None:
                first += (await ok("cam_audit", **bound, **opts, offset=page["next_offset"]))["rows"]
            test.assertEqual(path, {k: page[k] for k in path if k != "rows"} | {"rows": first})

    reply = await ok("cam_verify_audit_json", path=archive.name, expected_sha256=digest.upper())
    test.assertEqual((reply["schema_version"], reply["audit_profile"], reply["level_count"], reply["path_count"],
                      reply["row_count"], reply["sha256_matches"]),
                     (2, "rectangle_single_circle_island", 3, 54, 215, True))
    with TemporaryDirectory() as other:
        independent = Path(other).resolve()
        (independent / archive.name).write_bytes(raw)
        reader = Commands()
        test.assertEqual(reader.call_local("cam_verify_audit_json",
                                          {"path": archive.name, "expected_sha256": digest}, independent), reply)
        test.assertEqual(reader.get_document()["entity_count"], 0)
        test.assertEqual(list(independent.iterdir()), [independent / archive.name])
    test.assertIsNone((await ok("cam_verify_audit_json", path=archive.name))["sha256_matches"])
    await refuses("AUDIT_REPORT_SHA_MISMATCH", "cam_verify_audit_json", path=archive.name, expected_sha256="0" * 64)
    await refuses("OUTPUT_EXISTS", "cam_export_audit_json", output_path=archive.name, **bound)
    dual = args | {"entity_ids": ids}
    dual_preview = await ok("cam_preview", **dual)
    await refuses("AUDIT_UNSUPPORTED", "cam_export_audit_json", output_path="dual.cam-audit.json",
                  **dual, plan_hash=dual_preview["plan_hash"])
    test.assertEqual(await ok("get_document"), doc)
    moved = await ok("move_entities", entity_ids=[ids[0]], delta_mm=[1, 0], **guard(doc))
    await refuses("STALE_DOCUMENT", "cam_export_audit_json", output_path="old.cam-audit.json", **bound)
    await refuses("PREVIEW_MISMATCH", "cam_export_audit_json", output_path="old.cam-audit.json",
                  **(bound | guard(moved)))
    test.assertEqual({p.name for p in workspace.iterdir()}, existing | {source.name, archive.name})
    test.assertEqual(source.read_bytes(), original)
    test.assertEqual(archive.read_bytes(), raw)


def check_far_origin_walls(test, count):
    shift = 2 ** 35
    spec = SPEC | {"depth_mm": 1, "work_origin_mm": [-shift, -shift],
                   "stock_bounds_mm": [shift - 5, shift - 5, shift + 65, shift + 45]}
    source, reader = Commands(), Commands()
    ids = [source.create_polyline([(0, 0), (60, 0), (60, 40), (0, 40)], True, **source.guard())["entity_id"]]
    for xy in [(20, 20), (40, 20)][:count]:
        ids.append(source.create_circle(xy, 0.25, **source.guard())["entity_id"])
    args = {"entity_ids": ids, "spec": spec, **source.guard()}
    preview = source.cam_preview(**args)
    before = reader.get_document()
    with TemporaryDirectory() as folder:
        path = Path(folder) / "walls.cam-audit.json"
        receipt = source.cam_export_audit_json(path, **args, plan_hash=preview["plan_hash"])
        test.assertTrue(reader.cam_verify_audit_json(path, receipt["sha256"])["sha256_matches"])
        baseline = json.loads(path.read_bytes())
        setup = "circle_island_setup" if count == 1 else "two_circle_islands_setup"
        # The first centerline is exactly one radius inside the drawing at this origin.
        first = baseline["levels"][0]["paths"][0]["rows"][-2]
        test.assertEqual([v - shift for v in first["start_mm"][:2]], [2, 2])
        for i, delta in enumerate((1e-6, 1e-6, -1e-6, -1e-6)):
            with test.subTest(wall=i):
                changed = deepcopy(baseline)
                box = changed[setup]["boundary_drawing_bounds_mm"]
                edge = box[i]
                box[i] += delta
                test.assertEqual(edge + shift, box[i] + shift)  # lost in the work-coordinate layout
                payload = json.dumps(changed).encode()
                path.write_bytes(payload)
                with test.assertRaises(WorkbenchError) as caught:
                    reader.cam_verify_audit_json(path)
                test.assertEqual(caught.exception.code, "INVALID_AUDIT_REPORT")
                test.assertIn("外框", str(caught.exception))
                test.assertEqual(path.read_bytes(), payload)
                test.assertEqual(reader.get_document(), before)


class CircleIslandAuditReportTests(unittest.TestCase):
    def test_work_rounding_does_not_hide_an_outer_wall_intrusion(self):
        check_far_origin_walls(self, 1)

    def test_typed_mcp_saves_same_215_actions_and_independent_reader_needs_no_project(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            commands, server = Commands(), make_server(workspace)

            def dispatch(root, name, payload):
                try:
                    return {"ok": True, "result": commands.call_local(name, payload, root)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **payload):
                return (await server.call_tool(name, payload)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_circle_island_archive(self, request, workspace))

    def fixture(self):
        source, plan = test_circle_island_audit.CircleIslandAuditTests().fixture()
        return source, dict(entity_ids=plan["entity_ids"], spec=SPEC, plan_hash=plan["plan_hash"], **source.guard())

    def rejects(self, code, f, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as caught:
            f(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)

    def test_tampered_geometry_island_gap_or_cross_layer_sequence_is_refused(self):
        with TemporaryDirectory() as folder:
            file = Path(folder) / "tamper.cam-audit.json"
            source, args = self.fixture()
            source.cam_export_audit_json(file, **args)
            base = json.loads(file.read_bytes())

            def path(data, i=0, j=9):
                return data["levels"][i]["paths"][j]

            def swap(data):
                paths = data["levels"][2]["paths"]
                paths[8], paths[9] = paths[9], paths[8]
                paths[8]["path_index"], paths[9]["path_index"] = 8, 9

            for edit in (
                lambda d: d.update(schema_version=1),
                lambda d: d.update(mode="round_pocket"),
                lambda d: d["circle_island_setup"].update(island_center_drawing_mm=[29, 20]),
                lambda d: d["circle_island_setup"].update(island_radius_mm=5),
                lambda d: d["circle_island_setup"].update(boundary_drawing_bounds_mm=[0, 0, 61, 40]),
                lambda d: path(d).update(scan_row=7),
                lambda d: path(d).update(island_entity_id="forged"),
                lambda d: path(d)["island_clearance"].update(clearance_mm=1),
                lambda d: path(d)["rows"][0]["end_mm"].__setitem__(2, 5),
                lambda d: path(d)["rows"][0]["start_mm"].__setitem__(0, 0),
                lambda d: d["levels"][1]["paths"].pop(9),
                swap,
            ):
                forged = deepcopy(base)
                edit(forged)
                payload = json.dumps(forged).encode("utf-8")
                file.write_bytes(payload)
                self.rejects("INVALID_AUDIT_REPORT", Commands().cam_verify_audit_json, file)
                self.assertEqual(file.read_bytes(), payload)

    def test_exact_independent_distance_rejects_rounding_hidden_intrusion(self):
        claim = {"basis": "ideal_circular_xy_cut_only", "island_center_mm": [20, 15],
                 "island_radius_mm": 6, "cutter_radius_mm": 2,
                 "center_distance_mm": 8, "required_center_distance_mm": 8, "clearance_mm": 0}
        exact = (Fraction(20), Fraction(15))
        cam_audit_verify._check_island_distance(claim, ((0, 15), (12., 15)), exact, 6, 2, "test")
        self.assertIn("侵入圆岛", self.rejects(
            "INVALID_AUDIT_REPORT", cam_audit_verify._check_island_distance,
            claim, ((0, 15), (nextafter(12., inf), 15)), exact, 6, 2, "test"))

    def test_limits_prevalidation_and_write_failure_never_leave_a_partial_report(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder)
            file = workspace / "limit.cam-audit.json"
            source, args = self.fixture()
            before = source.get_document()
            for name, value, code in (
                ("engraving.cam_audit.MAX_REPORT_ROWS", 214, "AUDIT_REPORT_LIMIT"),
                ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128, "AUDIT_REPORT_LIMIT"),
                ("engraving.cam_audit.audit_report", lambda *_, **kw: {"mode": "pocket_raster"}, "INVALID_AUDIT_REPORT"),
                ("engraving.storage.os.fsync", lambda *a: (_ for _ in ()).throw(OSError("write failed")), "IO_ERROR"),
            ):
                with self.subTest(name=name), patch(name, value):
                    self.rejects(code, source.cam_export_audit_json, file, **args)
                self.assertEqual(list(workspace.iterdir()), [])
            source.cam_export_audit_json(file, **args)
            payload = file.read_bytes()
            for name, value in (("MAX_AUDIT_REPORT_BYTES", len(payload) - 1), ("MAX_REPORT_ROWS", 214)):
                with patch("engraving.cam_audit_verify." + name, value):
                    self.rejects("AUDIT_REPORT_LIMIT", source.cam_verify_audit_json, file)
            self.assertEqual(file.read_bytes(), payload)
            self.assertEqual(source.get_document(), before)
