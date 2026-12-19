"""Verify no-island rectangular scan archives without the original drawing."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_rectangle_audit import BORDER, SPEC


async def exercise_rectangle_archive(test, call, workspace, initial):
    guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
    outline = await call("create_polyline", vertices_mm=BORDER, closed=True, **guard)
    query = guard | {"expected_revision": outline["revision"], "entity_ids": [outline["entity_id"]],
                     "spec": SPEC}
    preview = await call("cam_preview", **query)
    bound = query | {"plan_hash": preview["plan_hash"]}
    before = await call("get_document")
    path = "rect.cam-audit.json"
    receipt = await call("cam_export_audit_json", output_path=path, **bound)
    result = await call("cam_verify_audit_json", path=path, expected_sha256=receipt["sha256"])
    test.assertEqual((result["mode"], result["row_count"], result["level_count"], result["path_count"]),
                     ("pocket_raster", 155, 3, 39))
    test.assertIs(result["sha256_matches"], True)
    saved = json.loads((workspace / path).read_bytes())
    page = await call("cam_audit", **bound, level_index=2, path_index=12)
    test.assertEqual(saved["levels"][2]["paths"][12]["rows"], page["rows"])
    test.assertEqual(saved["plan_hash"], page["plan_hash"])
    test.assertEqual(await call("get_document"), before)


class RectangleAuditReportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.path = self.root / "rect.cam-audit.json"
        self.source = Commands()
        self.outer = self.source.create_polyline(BORDER, True, **self.source.guard())["entity_id"]
        self.island = self.source.create_circle([130, -10], 6, **self.source.guard())["entity_id"]
        self.reader = Commands()

    def args(self, *, with_island=False):
        c = self.source
        opts = {"entity_ids": [self.outer, self.island] if with_island else [self.outer],
                "spec": SPEC, **c.guard()}
        return opts | {"plan_hash": c.cam_preview(**opts)["plan_hash"]}

    def assert_code(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        return str(exc.exception)

    def test_all_39_paths_match_live_and_verify_without_source_drawing(self):
        before = self.source.get_document()
        self.source.on_change = lambda: self.fail("export changed the drawing")
        args = self.args()
        receipt = self.source.cam_export_audit_json(self.path, **args)
        raw = self.path.read_bytes()
        report = json.loads(raw)
        self.assertEqual((report["schema_version"], report["scope"], report["mode"], report["units"]),
                         (1, "offline_preview_only", "pocket_raster", "mm"))
        self.assertEqual(report["work_origin_mm"], [110, -25])
        self.assertEqual(report["plan_hash"], args["plan_hash"])
        self.assertEqual(sha256(raw).hexdigest(), receipt["sha256"])
        self.assertEqual([level["z_mm"] for level in report["levels"]], [-1, -2, -2.5])
        for i, level in enumerate(report["levels"]):
            self.assertEqual(len(level["paths"]), 13)
            for j, path in enumerate(level["paths"]):
                page_args = args | {"level_index": i, "path_index": j}
                first = self.source.cam_audit(**page_args, limit=2)
                rest = self.source.cam_audit(**page_args, offset=first["next_offset"])
                self.assertEqual(first["scan_row"], path["path_index"])
                self.assertNotIn("scan_row", path)
                self.assertEqual(first["rows"] + rest["rows"], path["rows"])
                self.assertEqual({k: first[k] for k in path if k != "rows"},
                                 {k: v for k, v in path.items() if k != "rows"})
        summary = self.reader.cam_verify_audit_json(self.path, receipt["sha256"].upper())
        self.assertEqual((summary["row_count"], summary["path_count"], summary["level_count"]), (155, 39, 3))
        self.assertIs(summary["sha256_matches"], True)
        self.assertIs(self.reader.cam_verify_audit_json(self.path, "0" * 64)["sha256_matches"], False)
        self.assertIsNone(self.reader.cam_verify_audit_json(self.path)["sha256_matches"])
        self.assert_code("OUTPUT_EXISTS", self.source.cam_export_audit_json, self.path, **args)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.source.get_document(), before)

    @staticmethod
    def rebuild(report, overrides, keep=None):
        """Change XY while maintaining valid per-row metrics and the whole motion chain."""
        previous = None
        count = 0
        for i, level in enumerate(report["levels"]):
            if keep is not None:
                level["paths"] = level["paths"][:keep]
            z = level["z_mm"]
            for j, path in enumerate(level["paths"]):
                cut = path["rows"][-2]
                start, end = cut["start_mm"][:2], cut["end_mm"][:2]
                start, end, radius = overrides.get((i, j), (start, end, 2))
                a, b = [*start, 6], [*end, 6]
                motions = []
                if previous is not None and previous != a:
                    motions.append(("travel", previous, a))
                motions.extend([("approach", a, [*start, z]), ("cut", [*start, z], [*end, z]),
                                ("retract", [*end, z], b)])
                path["rows"] = [dict(row_index=k, motion=kind, geometry="line", start_mm=x, end_mm=y)
                                for k, (kind, x, y) in enumerate(motions)]
                path["total_rows"] = len(motions)
                path["cut_length_mm"] = abs(start[0] - end[0])
                path["stock_sweep"] = cam_audit._stock_sweep(
                    dict(min_x=min(start[0], end[0]), min_y=start[1], max_x=max(start[0], end[0]), max_y=end[1]),
                    {"tool_diameter_mm": radius * 2, "stock_bounds_mm": SPEC["stock_bounds_mm"]})
                previous = b
                count += len(motions)
        report["row_count"] = count

    def test_verifier_rejects_structurally_forged_rectangles(self):
        self.source.cam_export_audit_json(self.path, **self.args())
        baseline = json.loads(self.path.read_bytes())
        start, end = (baseline["levels"][0]["paths"][0]["rows"][1][key][:2]
                      for key in ("start_mm", "end_mm"))
        lo, hi = start[0], end[0]
        first_y = start[1]
        changes = (
            ("X 范围不一致", {(0, 1): ([hi - 1, 0], [lo, 0], 2)}, None),
            ("Y 严格递增", {(0, 1): ([hi, first_y], [lo, first_y], 2)}, None),
            ("Y 严格递增", {(0, 1): ([hi, first_y - 1], [lo, first_y - 1], 2)}, None),
            ("顺序交替", {(0, 1): ([lo, 0], [hi, 0], 2)}, None),
            ("毛坯或刀径不一致", {(0, 1): ([hi, 0], [lo, 0], 2.5)}, None),
            ("与第一层不一致", {(2, 1): ([hi, 0.5], [lo, 0.5], 2)}, None),
            ("至少需要两条", {}, 1),
        )
        for reason, edits, keep in changes:
            with self.subTest(reason=reason, edits=edits):
                forged = deepcopy(baseline)
                self.rebuild(forged, edits, keep)
                raw = json.dumps(forged).encode()
                self.path.write_bytes(raw)
                self.assertIn(reason, self.assert_code("INVALID_AUDIT_REPORT",
                                                       self.reader.cam_verify_audit_json, self.path))
                self.assertEqual(self.path.read_bytes(), raw)

        for reason, edit in (
            ("同一边界图元", lambda p: p.update(entity_id="wrong")),
            ("扫掠边界", lambda p: p["stock_sweep"].update(cutter_radius_mm=2.5)),
            ("不连续", lambda p: p["rows"][0]["start_mm"].__setitem__(0, 100)),
            ("安全平面", lambda p: p["rows"][0]["end_mm"].__setitem__(2, 5)),
            ("补偿方向", lambda p: p.update(side="outside")),
            ("恰有一个切削段", lambda p: p["rows"].insert(2, dict(p["rows"][2]))),
        ):
            with self.subTest(reason=reason):
                forged = deepcopy(baseline)
                edit(forged["levels"][0]["paths"][1])
                self.path.write_bytes(json.dumps(forged).encode())
                self.assertIn(reason, self.assert_code("INVALID_AUDIT_REPORT",
                                                       self.reader.cam_verify_audit_json, self.path))

    def test_export_checks_live_identity_and_fails_before_any_write(self):
        args = self.args()
        before = self.source.get_document()
        for bad, code in ((args | {"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
                          (args | {"expected_revision": args["expected_revision"] - 1}, "STALE_DOCUMENT"),
                          (self.args(with_island=True) | {"plan_hash": args["plan_hash"]}, "PREVIEW_MISMATCH")):
            self.assert_code(code, self.source.cam_export_audit_json, self.path, **bad)
        for name, value, code in (
            ("engraving.cam_audit.MAX_REPORT_ROWS", 154, "AUDIT_REPORT_LIMIT"),
            ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128, "AUDIT_REPORT_LIMIT"),
            ("engraving.cam_audit.audit_report", lambda _: {"mode": "pocket_raster"}, "INVALID_AUDIT_REPORT"),
        ):
            with self.subTest(name=name), patch(name, value):
                self.assert_code(code, self.source.cam_export_audit_json, self.path, **args)
                self.assertEqual(list(self.root.iterdir()), [])
        with patch("engraving.storage.os.fsync", side_effect=OSError("write failed")):
            self.assert_code("IO_ERROR", self.source.cam_export_audit_json, self.path, **args)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.source.get_document(), before)
