"""Version 3: validate both circular keep-outs without loading a source drawing."""

import asyncio
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.cam_audit import _stock_sweep
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_circle_island_audit_report import check_far_origin_walls
from test_mixed_wood_sample_roundtrip import guard
from test_two_circle_islands_audit import BORDER, CIRCLES, DEPTHS, ROWS, SPEC
import test_two_circle_islands_audit


async def exercise_two_island_archive(test, request, workspace):
    async def ok(tool, **kwargs):
        reply = await request(tool, **kwargs)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def rejects(code, tool, **kwargs):
        reply = await request(tool, **kwargs)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    async def current():
        return guard(await ok("get_document"))

    existing = {p.name for p in workspace.iterdir()}
    border = (await ok("create_polyline", vertices_mm=BORDER, closed=True, **await current()))["entity_id"]
    names = []
    for center, radius in (*CIRCLES, ([18, 9], 2)):
        names.append((await ok("create_circle", center_mm=center, radius_mm=radius, **await current()))["entity_id"])
    left, right, third = names
    source = workspace / "two-circles.cad.json"
    await ok("save_project_as", path=source.name, **await current())
    raw_source = source.read_bytes()
    state = await ok("get_document")
    query = {"entity_ids": [right, border, left], "spec": SPEC, **guard(state)}
    plan = await ok("cam_preview", **query)
    bound = query | {"plan_hash": plan["plan_hash"]}
    path = workspace / "two-circles.cam-audit.json"
    receipt = await ok("cam_export_audit_json", **bound, output_path=path.name)
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    report = json.loads(raw)
    test.assertEqual((receipt["row_count"], receipt["sha256"], receipt["bytes_written"]), (275, digest, len(raw)))
    test.assertEqual((report["schema_version"], report["plan_hash"], report["work_origin_mm"]),
                     (3, plan["plan_hash"], [10, 5]))
    setup = report["two_circle_islands_setup"]
    test.assertEqual((setup["boundary_entity_id"], setup["boundary_drawing_bounds_mm"], setup["tool_diameter_mm"],
                      setup["stock_bounds_mm"], setup["stepover_mm"], setup["safety_z_mm"]),
                     (border, [0, 0, 60, 40], 4, [-15, -10, 55, 40], 3, 6))
    test.assertEqual([r["island_entity_id"] for r in setup["islands"]], sorted([left, right]))
    test.assertEqual({row["island_entity_id"]: (row["island_center_drawing_mm"], row["island_radius_mm"])
                      for row in setup["islands"]}, {left: CIRCLES[0], right: CIRCLES[1]})
    test.assertEqual([level["z_mm"] for level in report["levels"]], DEPTHS)
    for i, layer in enumerate(report["levels"]):
        test.assertEqual([p["scan_row"] for p in layer["paths"]], ROWS)
        for j, cut in enumerate(layer["paths"]):
            opts = {"level_index": i, "path_index": j}
            page = await ok("cam_audit", **bound, **opts, limit=2 if j == 11 else 32)
            motions = page["rows"]
            if page["next_offset"] is not None:
                rest = await ok("cam_audit", **bound, **opts, offset=page["next_offset"])
                test.assertIsNone(rest["next_offset"])
                motions = motions + rest["rows"]
            test.assertEqual(cut, {k: page[k] for k in cut if k != "rows"} | {"rows": motions})

    summary = await ok("cam_verify_audit_json", path=path.name, expected_sha256=digest)
    test.assertEqual((summary["schema_version"], summary["audit_profile"], summary["level_count"],
                      summary["path_count"], summary["row_count"], summary["sha256_matches"]),
                     (3, "rectangle_two_circle_islands", 3, 69, 275, True))
    with TemporaryDirectory() as folder:
        empty = Path(folder).resolve()
        (empty / path.name).write_bytes(raw)
        reader = Commands()
        test.assertEqual(reader.call_local("cam_verify_audit_json", {"path": path.name,
                                            "expected_sha256": digest.upper()}, empty), summary)
        test.assertEqual(reader.get_document()["entity_count"], 0)
        test.assertEqual({p.name for p in empty.iterdir()}, {path.name})
    test.assertIsNone((await ok("cam_verify_audit_json", path=path.name))["sha256_matches"])
    await rejects("AUDIT_REPORT_SHA_MISMATCH", "cam_verify_audit_json", path=path.name, expected_sha256="0" * 64)
    await rejects("OUTPUT_EXISTS", "cam_export_audit_json", **bound, output_path=path.name)
    trial = query | {"entity_ids": [right, third, border, left]}
    three = await ok("cam_preview", **trial)
    await rejects("AUDIT_UNSUPPORTED", "cam_export_audit_json", **trial, plan_hash=three["plan_hash"],
                  output_path="three.cam-audit.json")
    test.assertEqual(await ok("get_document"), state)

    moved = await ok("move_entities", entity_ids=[right], delta_mm=[0, 6], **guard(state))
    await rejects("STALE_DOCUMENT", "cam_export_audit_json", **bound, output_path="stale.cam-audit.json")
    await rejects("PREVIEW_MISMATCH", "cam_export_audit_json", **(bound | guard(moved)),
                  output_path="stale.cam-audit.json")
    updated = query | guard(moved)
    plan2 = await ok("cam_preview", **updated)
    path2 = workspace / "offset-circles.cam-audit.json"
    new = await ok("cam_export_audit_json", **updated, plan_hash=plan2["plan_hash"], output_path=path2.name)
    variant = json.loads(path2.read_bytes())
    counts = Counter(p["scan_row"] for p in variant["levels"][0]["paths"])
    test.assertEqual((counts[0], counts[4], counts[7]), (1, 2, 3))
    checked = await ok("cam_verify_audit_json", path=path2.name, expected_sha256=new["sha256"])
    test.assertEqual((checked["sha256_matches"], checked["row_count"]), (True, new["row_count"]))
    test.assertEqual(await ok("get_document"), moved)
    test.assertEqual(path.read_bytes(), raw)
    test.assertEqual(source.read_bytes(), raw_source)
    test.assertEqual({x.name for x in workspace.iterdir()}, existing | {source.name, path.name, path2.name})


class TwoCircleIslandsAuditReportTests(unittest.TestCase):
    def test_work_rounding_does_not_hide_an_outer_wall_intrusion(self):
        check_far_origin_walls(self, 2)

    def test_typed_mcp_archives_both_islands_and_offset_variant(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            c, server = Commands(), make_server(workspace)

            def dispatch(root, tool, payload):
                try:
                    return {"ok": True, "result": c.call_local(tool, payload, root)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **payload):
                return (await server.call_tool(tool, payload)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_two_island_archive(self, request, workspace))

    def fixture(self):
        c, plan, _ = test_two_circle_islands_audit.TwoCircleIslandsAuditTests().fixture()
        return c, dict(entity_ids=plan["entity_ids"], spec=SPEC, plan_hash=plan["plan_hash"], **c.guard())

    def refused(self, code, run, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as error:
            run(*args, **kwargs)
        self.assertEqual(error.exception.code, code, str(error.exception))
        return str(error.exception)

    def test_forgeries_of_the_second_island_geometry_and_motion_fail_read_only(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "forged.cam-audit.json"
            c, args = self.fixture()
            c.cam_export_audit_json(p, **args)
            data = json.loads(p.read_bytes())

            def path(d):
                return d["levels"][0]["paths"][11]

            def introduce_second_island_intrusion(d):
                current = path(d)
                _, _, cut, retract = current["rows"]
                x = nextafter(31.0, inf)  # radius + tool = 6 at X=37
                cut["end_mm"][0] = retract["start_mm"][0] = retract["end_mm"][0] = x
                d["levels"][0]["paths"][12]["rows"][0]["start_mm"][0] = x
                y, lo = cut["start_mm"][1], cut["start_mm"][0]
                current["stock_sweep"] = _stock_sweep(
                    dict(min_x=lo, min_y=y, max_x=x, max_y=y), SPEC)
                current["cut_length_mm"] = x - lo

            for edit in (
                lambda d: d.update(schema_version=2),
                lambda d: d["two_circle_islands_setup"]["islands"].reverse(),
                lambda d: d["two_circle_islands_setup"]["islands"].__setitem__(1, d["two_circle_islands_setup"]["islands"][0]),
                lambda d: d["two_circle_islands_setup"]["islands"][1].update(island_radius_mm=2),
                lambda d: path(d)["island_entity_ids"].reverse(),
                lambda d: path(d)["island_clearances"].reverse(),
                lambda d: path(d)["island_clearances"][1].update(clearance_mm=1),
                lambda d: path(d)["island_clearances"].pop(),
                lambda d: d["levels"][1]["paths"].pop(11),
                lambda d: d["levels"][2]["paths"].reverse(),
                lambda d: path(d)["rows"][0]["end_mm"].__setitem__(2, 5),
                introduce_second_island_intrusion,
            ):
                forged = deepcopy(data)
                edit(forged)
                raw = json.dumps(forged).encode()
                p.write_bytes(raw)
                reason = self.refused("INVALID_AUDIT_REPORT", Commands().cam_verify_audit_json, p)
                if edit is introduce_second_island_intrusion:
                    self.assertIn("侵入圆岛", reason)
                self.assertEqual(p.read_bytes(), raw)

    def test_writer_and_reader_limits_never_leave_a_partial_or_changed_archive(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "limit.cam-audit.json"
            c, args = self.fixture()
            for target, limit in (("engraving.cam_audit.MAX_REPORT_ROWS", 274),
                                  ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128)):
                with patch(target, limit):
                    self.refused("AUDIT_REPORT_LIMIT", c.cam_export_audit_json, p, **args)
                self.assertEqual(list(Path(folder).iterdir()), [])
            with patch("engraving.storage.os.fsync", side_effect=OSError("write failed")):
                self.refused("IO_ERROR", c.cam_export_audit_json, p, **args)
            self.assertEqual(list(Path(folder).iterdir()), [])
            c.cam_export_audit_json(p, **args)
            before = p.read_bytes()
            for target, limit in (("MAX_REPORT_ROWS", 274), ("MAX_AUDIT_REPORT_BYTES", len(before) - 1)):
                with patch("engraving.cam_audit_verify." + target, limit):
                    self.refused("AUDIT_REPORT_LIMIT", c.cam_verify_audit_json, p)
            self.assertEqual(p.read_bytes(), before)
