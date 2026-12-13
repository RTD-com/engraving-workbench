"""Round-trip independent drill audit files while preserving existing archives."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_drill import SPEC


class DrillAuditReportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.path = self.root / "holes.cam-audit.json"
        self.source = Commands()
        self.ids = [self.source.create_circle(xy, 2, **self.source.guard())["entity_id"]
                    for xy in ((45, 25), (20, 15))]
        self.reader = Commands()

    def args(self, count=2):
        c = self.source
        opts = {"entity_ids": self.ids[:count], "spec": SPEC, **c.guard()}
        return opts | {"plan_hash": c.cam_preview(**opts)["plan_hash"]}

    def assert_code(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        return str(exc.exception)

    def test_durable_report_matches_live_pages_and_verifies_without_project(self):
        before = self.source.get_document()
        self.source.on_change = lambda: self.fail("export mutated the drawing")
        for count, expected_rows in ((2, 17), (1, 6)):
            with self.subTest(count=count):
                args = self.args(count)
                path = self.root / f"holes-{count}.cam-audit.json"
                saved = self.source.cam_export_audit_json(path, **args)
                raw = path.read_bytes()
                report = json.loads(raw)
                self.assertEqual((report["schema_version"], report["mode"], report["scope"]),
                                 (1, "drill_points", "offline_preview_only"))
                self.assertEqual(report["plan_hash"], args["plan_hash"])
                self.assertEqual(saved["sha256"], sha256(raw).hexdigest())
                self.assertEqual([level["z_mm"] for level in report["levels"]], [-1, -2, -2.5])
                for i, level in enumerate(report["levels"]):
                    for j, entry in enumerate(level["paths"]):
                        opts = args | {"level_index": i, "path_index": j}
                        first = self.source.cam_audit(**opts, limit=1)
                        rest = self.source.cam_audit(**opts, offset=first["next_offset"])
                        self.assertEqual(first["rows"] + rest["rows"], entry["rows"])
                        for key in ("entity_id", "role", "closed", "side", "stock_sweep", "cut_length_mm"):
                            self.assertEqual(entry[key], first[key])
                        self.assertNotIn("footprint", entry)  # one shape derivation: hole XY and cutter radius
                        self.assertEqual([row["motion"] for row in entry["rows"]],
                                         (["travel"] if count == 2 and (i or j) else []) + ["drill", "retract"])
                checked = self.reader.cam_verify_audit_json(path, saved["sha256"].upper())
                self.assertEqual((checked["row_count"], checked["path_count"], checked["level_count"]),
                                 (expected_rows, 3 * count, 3))
                self.assertIs(checked["sha256_matches"], True)
                self.assertIsNone(self.reader.cam_verify_audit_json(path)["sha256_matches"])
                self.assertIs(self.reader.cam_verify_audit_json(path, "0" * 64)["sha256_matches"], False)
                self.assert_code("OUTPUT_EXISTS", self.source.cam_export_audit_json, path, **args)
                self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.source.get_document(), before)

    @staticmethod
    def reanchor_last_hole(entry, x, y, radius=2):
        # Preserve continuity and all redundant dimensions; this exercises
        # independent layer signatures rather than an earlier malformed-row check.
        travel, drill, retract = entry["rows"]
        top, bottom = [x, y, 6], [x, y, -2.5]
        travel["end_mm"] = top
        drill.update(start_mm=top, end_mm=bottom)
        retract.update(start_mm=bottom, end_mm=top)
        entry["stock_sweep"].update(cutter_radius_mm=radius,
                                    swept_bounds_mm=[x-radius, y-radius, x+radius, y+radius],
                                    edge_margins_mm={"left": x-radius, "bottom": y-radius,
                                                     "right": 60-x-radius, "top": 40-y-radius})

    def test_readback_uses_preview_center_tolerance_in_work_coordinates(self):
        spec = SPEC | {"max_stepdown_mm": 3}
        c = self.source
        args = {"entity_ids": self.ids, "spec": spec, **c.guard()}
        c.cam_export_audit_json(self.path, **args, plan_hash=c.cam_preview(**args)["plan_hash"])
        report = json.loads(self.path.read_bytes())
        before = self.reader.get_document()
        # A diagonal may be longer than 1e-8 mm with both components below it.
        for dx, dy, duplicate in ((5e-9, 0, True), (4e-9, 4e-9, True), (8e-9, 8e-9, False)):
            with self.subTest(dx=dx, dy=dy):
                other = c.create_circle((20 + dx, 15 + dy), 2, **c.guard())["entity_id"]
                ids = [self.ids[1], other]
                self.reanchor_last_hole(report["levels"][0]["paths"][-1], 10 + dx, 10 + dy)
                payload = json.dumps(report).encode()
                self.path.write_bytes(payload)
                if duplicate:
                    self.assert_code("DRILL_DUPLICATE_CENTER", c.cam_preview, ids, spec, **c.guard())
                    reason = self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json, self.path)
                    self.assertIn("重复孔心", reason)
                else:
                    c.cam_preview(ids, spec, **c.guard())
                    self.assertEqual(self.reader.cam_verify_audit_json(self.path)["path_count"], 2)
                self.assertEqual(self.path.read_bytes(), payload)
                self.assertEqual(self.reader.get_document(), before)

    def test_verifier_rejects_wrong_roles_motions_and_hole_order(self):
        self.source.cam_export_audit_json(self.path, **self.args())
        baseline = json.loads(self.path.read_bytes())
        for reason, change in (
            ("非钻孔角色", lambda p: p.update(role="centerline")),
            ("不能标为闭环", lambda p: p.update(closed=True)),
            ("没有 XY 切削长度", lambda p: p.update(cut_length_mm=0.5)),
            ("几何类型", lambda p: p["rows"][1].update(geometry="arc")),
            ("几何类型", lambda p: p["rows"][1].update(motion="retract")),
            ("不连续", lambda p: p["rows"][0]["start_mm"].__setitem__(0, 100)),
            ("安全平面", lambda p: p["rows"][0]["end_mm"].__setitem__(2, 5)),
            ("垂直", lambda p: p["rows"][1]["end_mm"].__setitem__(0, 34)),
            ("深度", lambda p: p["rows"][1]["end_mm"].__setitem__(2, -2)),
            ("虚拟安全平面", lambda p: p["rows"][2]["end_mm"].__setitem__(2, 5)),
            ("钻孔投影", lambda p: p["stock_sweep"].update(cutter_radius_mm=3)),
            ("与第一层不一致", lambda p: self.reanchor_last_hole(p, 36, 20)),
            ("毛坯或刀径不一致", lambda p: self.reanchor_last_hole(p, 35, 20, radius=3)),
        ):
            with self.subTest(change=change):
                report = deepcopy(baseline)
                change(report["levels"][-1]["paths"][-1])
                self.path.write_text(json.dumps(report), encoding="utf-8")
                self.assertIn(reason, self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                        self.path))

        report = deepcopy(baseline)
        first, last = report["levels"][-1]["paths"]
        last["entity_id"] = first["entity_id"]
        self.path.write_text(json.dumps(report), encoding="utf-8")
        self.assertIn("重复图元", self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                     self.path))

        report = deepcopy(baseline)
        first, last = report["levels"][-1]["paths"]
        self.reanchor_last_hole(last, 10, 10)
        last["rows"].pop(0)
        for i, row in enumerate(last["rows"]):
            row["row_index"] = i
        last["total_rows"] -= 1
        report["row_count"] -= 1
        self.path.write_text(json.dumps(report), encoding="utf-8")
        self.assertIn("重复孔心", self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                     self.path))

        report = deepcopy(baseline)
        paths = report["levels"][-1]["paths"]
        paths.reverse()
        previous = [35, 20, 6]
        for i, p in enumerate(paths):
            travel, drill = p["rows"][:2]
            if drill["start_mm"] == previous:
                p["rows"].pop(0)
                for row_index, row in enumerate(p["rows"]):
                    row["row_index"] = row_index
                p["total_rows"] -= 1
                report["row_count"] -= 1
            else:
                travel["start_mm"] = previous
            previous = p["rows"][-1]["end_mm"]
            p["path_index"] = i
        self.path.write_text(json.dumps(report), encoding="utf-8")
        self.assertIn("顺序与第一层", self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                       self.path))

    def test_typed_tools_validate_before_writing_and_preserve_resource_guards(self):
        args = self.args()
        before = self.source.get_document()
        self.assert_code("PREVIEW_MISMATCH", self.source.cam_export_audit_json, self.path,
                         **(args | {"plan_hash": "0" * 64}))
        for name, value, code in (
            ("engraving.cam_audit.MAX_REPORT_ROWS", 5, "AUDIT_REPORT_LIMIT"),
            ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128, "AUDIT_REPORT_LIMIT"),
            ("engraving.cam_audit.audit_report", lambda _: {"mode": "drill_points"}, "INVALID_AUDIT_REPORT"),
        ):
            with self.subTest(name=name), patch(name, value):
                self.assert_code(code, self.source.cam_export_audit_json, self.path, **args)
                self.assertEqual(list(self.root.iterdir()), [])
        with patch("engraving.storage.os.fsync", side_effect=OSError("simulated failed write")):
            self.assert_code("IO_ERROR", self.source.cam_export_audit_json, self.path, **args)
        self.assertEqual(list(self.root.iterdir()), [])

        async def run():
            server = make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda workspace, tool, fields:
                       {"ok": True, "result": self.source.call_local(tool, fields, workspace)}):
                receipt = await server.call_tool("cam_export_audit_json", args | {"output_path": self.path.name})
                digest = receipt.structured_content["result"]["sha256"]
                checked = await server.call_tool("cam_verify_audit_json", {"path": self.path.name,
                                                                            "expected_sha256": digest})
                self.assertEqual(checked.structured_content["result"]["mode"], "drill_points")
                self.assertIs(checked.structured_content["result"]["sha256_matches"], True)

        asyncio.run(run())
        self.assertEqual(self.source.get_document(), before)
