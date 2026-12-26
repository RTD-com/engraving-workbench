"""Integrity and geometry checks for one bounded offline CAM report."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_cam_direction import SPEC, shape


class CamAuditReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = Commands()
        self.ids = shape(self.c)
        self.params = dict(entity_ids=self.ids, spec=SPEC | {"direction": "clockwise"}, **self.c.guard())
        self.preview = self.c.cam_preview(**self.params)
        self.params["plan_hash"] = self.preview["plan_hash"]
        self.target = self.root / "rounded-panel.cam-audit.json"

    def export(self, **overrides):
        return self.c.call_local("cam_export_audit_json",
                                 {"output_path": self.target.name, **self.params, **overrides}, self.root)

    def test_complete_report_round_trips_in_order_without_editing(self):
        project = self.root / "example.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        initial, original = self.c.get_document(), project.read_bytes()
        self.c.on_change = lambda: self.fail("export must not mutate the project")
        with patch.object(self.c, "cam_preview", wraps=self.c.cam_preview) as compute:
            result = self.export()
        self.assertEqual(compute.call_count, 1)
        raw = self.target.read_bytes()
        report = json.loads(raw)
        self.assertEqual((result["bytes_written"], result["sha256"]), (len(raw), sha256(raw).hexdigest()))
        self.assertEqual((report["schema_version"], report["units"], report["scope"]), (1, "mm", "offline_preview_only"))
        self.assertEqual((report["plan_hash"], report["work_origin_mm"]), (self.params["plan_hash"], [10, -5]))
        self.assertEqual([level["z_mm"] for level in report["levels"]], [-1, -2, -2.5])
        all_rows = []
        for level, group in enumerate(report["levels"]):
            self.assertEqual(group["level_index"], level)
            self.assertEqual([p["role"] for p in group["paths"]], ["hole", "outer"])
            self.assertEqual([p["entity_id"] for p in group["paths"]], self.ids[::-1])
            for path, item in enumerate(group["paths"]):
                args = self.params | {"level_index": level, "path_index": path}
                first = self.c.cam_audit(**args, limit=2)
                second = self.c.cam_audit(**args, offset=first["next_offset"])
                self.assertEqual(item["rows"], first["rows"] + second["rows"])
                self.assertEqual(item["stock_sweep"], first["stock_sweep"])
                self.assertEqual(item["total_rows"], len(item["rows"]))
                self.assertAlmostEqual(item["cut_length_mm"], (6 * pi, 192 + 16 * pi)[path])
                arcs = [r for r in item["rows"] if r["geometry"] == "arc"]
                self.assertEqual([r["radius_mm"] for r in arcs], [3, 3] if path == 0 else [8] * 4)
                self.assertTrue(all(r["sweep_deg"] == (-180 if path == 0 else -90) for r in arcs))
                if path == 0:
                    self.assertTrue(all(r["center_mm"][:2] == [20, 20] for r in arcs))
                all_rows.extend(item["rows"])
        self.assertEqual((report["row_count"], result["row_count"]), (len(all_rows), len(all_rows)))
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(all_rows, all_rows[1:])))
        self.assertEqual(self.c.get_document(), initial)
        self.assertEqual(project.read_bytes(), original)
        self.assertEqual(self.c.cam_list(self.c.document.id)["operations"], [])
        same = self.export(output_path="second.cam-audit.json")
        self.assertEqual((self.root / same["filename"]).read_bytes(), raw)
        with self.assertRaises(WorkbenchError) as exc:
            self.export()
        self.assertEqual(exc.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(self.target.read_bytes(), raw)

    def test_rejects_mismatched_preview_invalid_destinations_and_unsupported_mode(self):
        initial = self.c.get_document()
        for change, reason in (
            ({"expected_revision": initial["revision"] - 1}, "STALE_DOCUMENT"),
            ({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
            ({"plan_hash": "short"}, "INVALID_ARGUMENT"),
            ({"spec": SPEC | {"mode": "drill_points"}}, "DRILL_CIRCLE_REQUIRED"),
            ({"spec": SPEC | {"mode": "annular_pocket", "stepover_mm": 2}}, "AUDIT_UNSUPPORTED"),
            ({"output_path": "round-panel.json"}, "INVALID_FILE"),
            ({"output_path": "../outside.cam-audit.json"}, "PATH_OUTSIDE_WORKSPACE"),
        ):
            with self.subTest(reason=reason), self.assertRaises(WorkbenchError) as exc:
                self.export(**change)
            self.assertEqual(exc.exception.code, reason)
            self.assertEqual(self.c.get_document(), initial)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_circle_only_report_never_silently_filters_a_mixed_selection(self):
        initial = self.c.get_document()
        outer, circle = self.ids
        for spec, reason in (
            (SPEC | {"mode": "drill_points", "tool_diameter_mm": 10}, "DRILL_CIRCLE_REQUIRED"),
            (SPEC | {"mode": "round_pocket", "stepover_mm": 2}, "ROUND_POCKET_SELECTION"),
        ):
            # A valid hash for the circle would mask a dropped outer profile.
            preview = self.c.cam_preview(entity_ids=[circle], spec=spec, **self.c.guard())
            for ids in ([outer, circle], [circle, outer]):
                with self.subTest(mode=spec["mode"], circle_first=ids[0] == circle):
                    with self.assertRaises(WorkbenchError) as exc:
                        self.export(entity_ids=ids, spec=spec, plan_hash=preview["plan_hash"])
                    self.assertEqual(exc.exception.code, reason)
                    self.assertEqual(self.c.get_document(), initial)
                    self.assertEqual(list(self.root.iterdir()), [])

    def test_row_and_byte_limits_and_failed_write_leave_no_target_or_temp_file(self):
        for subject, value, code in (
            ("engraving.cam_audit.MAX_REPORT_ROWS", 5, "AUDIT_REPORT_LIMIT"),
            ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128, "AUDIT_REPORT_LIMIT"),
        ):
            with self.subTest(subject=subject), patch(subject, value), self.assertRaises(WorkbenchError) as exc:
                self.export()
            self.assertEqual(exc.exception.code, code)
            self.assertEqual(list(self.root.iterdir()), [])
        with patch("engraving.storage.os.fsync", side_effect=OSError("simulated write failure")):
            with self.assertRaises(WorkbenchError) as exc:
                self.export()
        self.assertEqual(exc.exception.code, "IO_ERROR")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_malformed_interpath_transfer_is_refused_without_rebuilding_it(self):
        altered = deepcopy(self.preview)
        travel = altered["levels"][0]["paths"][1]["motions"][0]
        self.assertEqual(travel["kind"], "travel")
        travel["from_mm"][0] += 1
        with self.assertRaises(WorkbenchError) as exc:
            cam_audit.audit_report(altered)
        self.assertEqual(exc.exception.code, "AUDIT_DISCONTINUITY")

    def test_typed_tool_can_export_open_on_line_geometry_and_rejects_unknown_parameters(self):
        line = self.c.create_line([15, 5], [18, 9], **self.c.guard())["entity_id"]
        params = {"entity_ids": [line], "spec": SPEC | {"mode": "on_line",
                  "depth_mm": 1, "compensation": "none"}, **self.c.guard()}
        plan = self.c.cam_preview(**params)
        args = params | {"plan_hash": plan["plan_hash"], "output_path": self.target.name}
        server = make_server(self.root)

        async def run():
            schema = next(t.input_schema for t in await server.list_tools() if t.name == "cam_export_audit_json")
            self.assertFalse(schema["additionalProperties"])
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, fields:
                       {"ok": True, "result": self.c.call_local(tool, fields, ws)}) as dispatch:
                for bad in ({"unexpected": 1}, {"expected_revision": True}, {"output_path": 20}):
                    with self.assertRaises(ToolError):
                        await server.call_tool("cam_export_audit_json", args | bad)
                dispatch.assert_not_called()
                response = await server.call_tool("cam_export_audit_json", args)
                self.assertEqual(response.structured_content["result"]["row_count"], 3)

        asyncio.run(run())
        path, = json.loads(self.target.read_bytes())["levels"][0]["paths"]
        self.assertFalse(path["closed"])
        self.assertEqual(path["cut_length_mm"], 5)
        self.assertEqual(path["rows"][1]["start_mm"], [5, 10, -1])
        self.assertEqual(path["rows"][1]["end_mm"], [8, 14, -1])
