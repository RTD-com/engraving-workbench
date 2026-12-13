"""Independent, project-free checks of genuine and malformed offline audit files."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_cam_direction import SPEC, shape


class CamAuditVerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "saved.cam-audit.json"
        source = Commands()
        args = {"entity_ids": shape(source), "spec": SPEC, **source.guard()}
        self.archive = source.cam_export_audit_json(self.path, **args,
                                                    plan_hash=source.cam_preview(**args)["plan_hash"])
        self.raw = self.path.read_bytes()
        self.report = json.loads(self.raw)
        self.reader = Commands()

    def read(self, **opts):
        return self.reader.call_local("cam_verify_audit_json", {"path": self.path.name, **opts}, self.root)

    def refuses(self, code, **opts):
        with self.assertRaises(WorkbenchError) as exc:
            self.read(**opts)
        self.assertEqual(exc.exception.code, code)
        return str(exc.exception)

    def test_reader_needs_no_source_and_hash_state_is_explicit(self):
        before = self.reader.get_document()
        self.reader.on_change = lambda: self.fail("validation wrote to the project")
        receipt = self.read()
        self.assertEqual((receipt["level_count"], receipt["path_count"], receipt["row_count"]),
                         (3, 6, self.archive["row_count"]))
        self.assertEqual(receipt["plan_hash"], self.archive["plan_hash"])
        self.assertEqual((receipt["bytes_read"], receipt["sha256"]), (len(self.raw), sha256(self.raw).hexdigest()))
        self.assertIsNone(receipt["sha256_matches"])
        self.assertTrue(self.read(expected_sha256=self.archive["sha256"].upper())["sha256_matches"])
        self.assertFalse(self.read(expected_sha256="0" * 64)["sha256_matches"])
        self.assertEqual(self.reader.get_document(), before)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_accepts_real_same_xy_between_depths_without_artificial_travel(self):
        source = Commands()
        ring = source.create_circle([30, 15], 5, **source.guard())["entity_id"]
        line = source.create_line([12, 5], [15, 9], **source.guard())["entity_id"]
        for mode, entity in (("closed_profile", ring), ("on_line", line)):
            with self.subTest(mode=mode):
                path = self.root / (mode + ".cam-audit.json")
                args = {"entity_ids": [entity], "spec": SPEC | {"mode": mode}, **source.guard()}
                receipt = source.cam_export_audit_json(path, **args, plan_hash=source.cam_preview(**args)["plan_hash"])
                subreport = json.loads(path.read_bytes())
                self.assertEqual(subreport["levels"][1]["paths"][0]["rows"][0]["motion"],
                                 "approach" if mode == "closed_profile" else "travel")
                self.assertEqual(self.read(path=path.name)["row_count"], receipt["row_count"])

    def test_malformed_row_path_and_level_metadata_are_detected(self):
        cases = (
            ("version", lambda r: r.update(schema_version=True), "版本"),
            ("scope", lambda r: r.update(scope="machine"), "报告"),
            ("row count", lambda r: r.update(row_count=r["row_count"] - 1), "动作计数"),
            ("depth", lambda r: r["levels"][1].update(z_mm=r["levels"][0]["z_mm"]), "递深"),
            ("path order", lambda r: r["levels"][0]["paths"].reverse(), "索引"),
            ("broken transfer", lambda r: r["levels"][0]["paths"][1]["rows"][0]["start_mm"].__setitem__(0, 5),
             "不连续"),
            ("missing arc radius", lambda r: r["levels"][0]["paths"][0]["rows"][1].pop("radius_mm"), "字段"),
            ("invalid arc radius", lambda r: r["levels"][0]["paths"][0]["rows"][1].update(radius_mm=False), "有限"),
            ("wrong cut length", lambda r: r["levels"][0]["paths"][0].update(cut_length_mm=7), "切削长度"),
            ("wrong depth row", lambda r: r["levels"][0]["paths"][0]["rows"][1]["end_mm"].__setitem__(2, -10),
             "切削动作深度"),
        )
        for title, change, message in cases:
            with self.subTest(title=title):
                modified = deepcopy(self.report)
                change(modified)
                payload = json.dumps(modified).encode()
                self.path.write_bytes(payload)
                self.assertIn(message, self.refuses("INVALID_AUDIT_REPORT"))
                self.assertEqual(self.path.read_bytes(), payload)

    def test_closed_profile_arc_geometry_and_direction_are_independently_checked(self):
        before = self.reader.get_document()
        path0 = self.report["levels"][0]["paths"][0]
        arc_index = next(i for i, row in enumerate(path0["rows"]) if row["geometry"] == "arc")

        def arc_of_first_path(report, level=0, path=0):
            rows = report["levels"][level]["paths"][path]["rows"]
            return next(row for row in rows if row["geometry"] == "arc")

        # Inner circle: shifting the center by 0.25 mm does not alter the
        # arc length or the streamed row endpoints, but cannot describe those points.
        shifted = deepcopy(self.report)
        arc_of_first_path(shifted)["center_mm"][0] += 0.25
        # Rounded rectangle: a signed quarter-turn in the other direction
        # has the same length, but reaches a different measured endpoint.
        bad_direction = deepcopy(self.report)
        arc = arc_of_first_path(bad_direction, path=1)
        self.assertEqual(abs(arc["sweep_deg"]), 90)
        arc["sweep_deg"] *= -1
        # A half or full turn can reach the same endpoint in either direction.
        # Nonetheless a deeper layer may not silently reverse this circle arc.
        drift = deepcopy(self.report)
        arc = arc_of_first_path(drift, level=1)
        self.assertIn(abs(arc["sweep_deg"]), (180, 360))
        arc["sweep_deg"] *= -1

        for bad, message in ((shifted, f"rows[{arc_index}]"),
                             (bad_direction, "带符号扫角"), (drift, "第一层不一致")):
            with self.subTest(message=message):
                raw = json.dumps(bad).encode("utf-8")
                self.path.write_bytes(raw)
                self.assertIn(message, self.refuses("INVALID_AUDIT_REPORT"))
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertEqual(self.reader.get_document(), before)
        self.path.write_bytes(self.raw)
        self.assertEqual(self.read()["path_count"], 6)
        self.assertEqual(self.reader.get_document(), before)

    def test_closed_profile_with_exact_far_coordinates_can_still_be_read(self):
        source = Commands()
        ring = source.create_circle([30, 15], 5, **source.guard())["entity_id"]
        # Binary64 numbers here have ulps over the nominal arc rounding
        # ceiling, but the cardinal extents and radius remain exactly spaced.
        offset = 2 ** 40
        args = {"entity_ids": [ring], "spec": SPEC | {
            "mode": "closed_profile", "work_origin_mm": [-offset, 0],
            "stock_bounds_mm": [-1e15, -100, 1e15, 100],
        }, **source.guard()}
        path = self.root / "far-circle.cam-audit.json"
        receipt = source.cam_export_audit_json(path, **args, plan_hash=source.cam_preview(**args)["plan_hash"])
        raw = path.read_bytes()
        arc = next(row for row in json.loads(raw)["levels"][0]["paths"][0]["rows"]
                   if row["geometry"] == "arc")
        self.assertEqual(arc["center_mm"][:2], [offset + 30, 15])
        self.assertEqual(abs(arc["start_mm"][0] - arc["center_mm"][0]), arc["radius_mm"])
        self.assertEqual(self.read(path=path.name)["row_count"], receipt["row_count"])
        self.assertEqual(path.read_bytes(), raw)

    def test_invalid_json_and_resource_limits_are_rejected_read_only(self):
        for raw in (b"", b"\xff", self.raw[:-3], b'{"scope":"fake",' + self.raw[1:],
                    self.raw.replace(b'"row_count":', b'"row_count":NaN,"x":', 1),
                    self.raw.replace(b'"z_mm":-1.0', b'"z_mm":1e1000', 1)):
            self.path.write_bytes(raw)
            self.refuses("INVALID_AUDIT_REPORT")
        self.path.write_bytes(self.raw)
        with patch("engraving.cam_audit_verify.MAX_AUDIT_REPORT_BYTES", len(self.raw) - 1):
            self.refuses("AUDIT_REPORT_LIMIT")
        misleading = self.report | {"row_count": 1}
        self.path.write_text(json.dumps(misleading))
        with patch("engraving.cam_audit_verify.MAX_REPORT_ROWS", 5):
            self.refuses("AUDIT_REPORT_LIMIT")

    def test_typed_mcp_and_workspace_guards(self):
        for options, code in (
            ({"path": "../outside.cam-audit.json"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "missing.cam-audit.json"}, "FILE_NOT_FOUND"),
            ({"path": "drawing.json"}, "INVALID_FILE"),
            ({"expected_sha256": "not-a-digest"}, "INVALID_ARGUMENT"),
        ):
            with self.subTest(options=options):
                self.refuses(code, **options)

        async def run():
            server = make_server(self.root)
            schema = next(x.input_schema for x in await server.list_tools() if x.name == "cam_verify_audit_json")
            self.assertFalse(schema["additionalProperties"])
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, fields:
                       {"ok": True, "result": self.reader.call_local(tool, fields, ws)}) as dispatch:
                for invalid in ({"unexpected": 4}, {"path": 0}, {"expected_sha256": True}):
                    with self.assertRaises(ToolError):
                        await server.call_tool("cam_verify_audit_json", {"path": self.path.name, **invalid})
                dispatch.assert_not_called()
                result = await server.call_tool("cam_verify_audit_json", {"path": self.path.name})
                self.assertEqual(result.structured_content["result"], self.read())

        asyncio.run(run())
