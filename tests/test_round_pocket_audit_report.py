"""Round-pocket audit archives remain independently checkable and offline."""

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
from test_round_pocket import SPEC


async def exercise_round_archive(test, call, workspace, initial):
    guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
    outer = await call("create_circle", center_mm=[30, 20], radius_mm=10, **guard)
    query = guard | {"expected_revision": outer["revision"], "entity_ids": [outer["entity_id"]], "spec": SPEC}
    plan = await call("cam_preview", **query)
    bound = query | {"plan_hash": plan["plan_hash"]}
    before = await call("get_document")
    path = "round.cam-audit.json"
    receipt = await call("cam_export_audit_json", output_path=path, **bound)
    checked = await call("cam_verify_audit_json", path=path, expected_sha256=receipt["sha256"])
    test.assertEqual((checked["mode"], checked["level_count"], checked["path_count"], checked["row_count"]),
                     ("round_pocket", 3, 18, 71))
    test.assertIs(checked["sha256_matches"], True)
    saved = json.loads((workspace / path).read_bytes())
    page = await call("cam_audit", **bound, level_index=2, path_index=5)
    test.assertEqual(saved["levels"][2]["paths"][5]["rows"], page["rows"])
    test.assertEqual(saved["plan_hash"], page["plan_hash"])
    test.assertEqual(await call("get_document"), before)


class RoundPocketAuditReportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name).resolve()
        self.path = self.workspace / "round.cam-audit.json"
        self.c = Commands()
        self.reader = Commands()
        self.large, self.small, self.offset = [
            self.c.create_circle(center, radius, **self.c.guard())["entity_id"]
            for center, radius in (([30, 20], 10), ([30, 20], 3), ([31, 20], 3))
        ]

    def args(self, ids, spec=SPEC):
        params = {"entity_ids": ids, "spec": spec, **self.c.guard()}
        return params | {"plan_hash": self.c.cam_preview(**params)["plan_hash"]}

    def assert_code(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        return str(exc.exception)

    def test_matches_all_live_pages_and_independent_reader_needs_no_source(self):
        before = self.c.get_document()
        self.c.on_change = lambda: self.fail("archive changed the project")
        for outline, count, total in ((self.large, 6, 71), (self.small, 1, 11)):
            with self.subTest(count=count):
                args = self.args([outline])
                target = self.workspace / f"round-{count}.cam-audit.json"
                saved = self.c.cam_export_audit_json(target, **args)
                raw = target.read_bytes()
                body = json.loads(raw)
                self.assertEqual((body["schema_version"], body["mode"], body["scope"], body["work_origin_mm"]),
                                 (1, "round_pocket", "offline_preview_only", [10, 5]))
                self.assertEqual((body["plan_hash"], saved["sha256"]), (args["plan_hash"], sha256(raw).hexdigest()))
                self.assertEqual([level["z_mm"] for level in body["levels"]], [-1, -2, -2.5])
                for i, level in enumerate(body["levels"]):
                    self.assertEqual(len(level["paths"]), count)
                    for j, path in enumerate(level["paths"]):
                        options = args | {"level_index": i, "path_index": j}
                        first = self.c.cam_audit(**options, limit=2)
                        remaining = self.c.cam_audit(**options, offset=first["next_offset"])
                        self.assertEqual(first["scan_row"], path["path_index"])
                        self.assertNotIn("scan_row", path)
                        self.assertEqual(path["rows"], first["rows"] + remaining["rows"])
                        for k in path.keys() - {"rows"}:
                            self.assertEqual(path[k], first[k])
                checked = self.reader.cam_verify_audit_json(target, saved["sha256"].upper())
                self.assertEqual((checked["row_count"], checked["level_count"], checked["path_count"]),
                                 (total, 3, count * 3))
                self.assertIs(checked["sha256_matches"], True)
                self.assertIsNone(self.reader.cam_verify_audit_json(target)["sha256_matches"])
                self.assertIs(self.reader.cam_verify_audit_json(target, "0" * 64)["sha256_matches"], False)
                self.assert_code("OUTPUT_EXISTS", self.c.cam_export_audit_json, target, **args)
                self.assertEqual(target.read_bytes(), raw)
        self.assertEqual(self.c.get_document(), before)

    @staticmethod
    def rebuild(body, alter):
        """Keep motion connectivity and each path's redundant fields consistent while altering XY."""
        previous = None
        count = 0
        for i, level in enumerate(body["levels"]):
            depth = level["z_mm"]
            for j, path in enumerate(level["paths"]):
                cut = path["rows"][-2]
                a, b = cut["start_mm"][:2], cut["end_mm"][:2]
                a, b = alter.get((i, j), lambda a, b: (a, b))(a, b)
                first, last = [*a, 6], [*b, 6]
                motions = []
                if previous is not None and previous != first:
                    motions.append(("travel", previous, first))
                motions.extend((("approach", first, [*a, depth]), ("cut", [*a, depth], [*b, depth]),
                                ("retract", [*b, depth], last)))
                path["rows"] = [dict(row_index=k, motion=kind, geometry="line", start_mm=x, end_mm=y)
                                for k, (kind, x, y) in enumerate(motions)]
                path["total_rows"] = len(motions)
                path["cut_length_mm"] = abs(a[0] - b[0])
                low, high = sorted((a[0], b[0]))
                path["stock_sweep"] = cam_audit._stock_sweep(
                    dict(min_x=low, max_x=high, min_y=a[1], max_y=b[1]),
                    {"tool_diameter_mm": 4, "stock_bounds_mm": path["stock_sweep"]["stock_bounds_mm"]})
                count += len(motions)
                previous = last
        body["row_count"] = count

    def test_rejects_plausible_local_motions_that_break_circle_pattern(self):
        self.c.cam_export_audit_json(self.path, **self.args([self.large]))
        baseline = json.loads(self.path.read_bytes())
        for where, reason, alter in (
            ((0, 1), "X 中点", lambda a, b: ([a[0]+.25, a[1]], [b[0]+.25, b[1]])),
            ((0, 1), "同一内部圆周", lambda a, b: ([a[0]-.25, a[1]], [b[0]+.25, b[1]])),
            ((0, 1), "行距不均匀", lambda a, b: ([a[0], a[1]+.25], [b[0], b[1]+.25])),
            ((0, 1), "Y 严格递增", lambda a, b: ([a[0], 0], [b[0], 0])),
            ((0, 1), "方向未按顺序", lambda a, b: (b, a)),
            ((2, 1), "与第一层不一致", lambda a, b: ([a[0], a[1]+.25], [b[0], b[1]+.25])),
        ):
            with self.subTest(where=where, reason=reason):
                body = deepcopy(baseline)
                self.rebuild(body, {where: alter})
                raw = json.dumps(body).encode()
                self.path.write_bytes(raw)
                self.assertIn(reason, self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                       self.path))
                self.assertEqual(self.path.read_bytes(), raw)
        for reason, change in (
            ("同一边界", lambda p: p.update(entity_id="different")),
            ("扫掠边界", lambda p: p["stock_sweep"].update(cutter_radius_mm=3)),
            ("不连续", lambda p: p["rows"][0]["start_mm"].__setitem__(2, 5)),
            ("退刀", lambda p: p["rows"][3]["end_mm"].__setitem__(2, 5)),
            ("补偿方向", lambda p: p.update(side="outside")),
            ("恰有一个切削段", lambda p: p["rows"].insert(2, dict(p["rows"][2]))),
        ):
            with self.subTest(reason=reason):
                body = deepcopy(baseline)
                change(body["levels"][0]["paths"][1])
                self.path.write_bytes(json.dumps(body).encode())
                detail = self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json, self.path)
                self.assertIn(reason, detail)

    def test_translated_large_work_coordinates_verify_and_shift_is_not_hidden(self):
        shift = 1e9
        settings = SPEC | {
            "work_origin_mm": [10 - shift, 5 + shift],
            "stock_bounds_mm": [SPEC["stock_bounds_mm"][0] + shift, SPEC["stock_bounds_mm"][1] - shift,
                                SPEC["stock_bounds_mm"][2] + shift, SPEC["stock_bounds_mm"][3] - shift],
        }
        receipt = self.c.cam_export_audit_json(self.path, **self.args([self.large], settings))
        self.assertIs(self.reader.cam_verify_audit_json(self.path, receipt["sha256"])["sha256_matches"], True)
        body = json.loads(self.path.read_bytes())
        self.rebuild(body, {(0, 2): lambda a, b: ([a[0]+.01, a[1]], [b[0]+.01, b[1]])})
        self.path.write_bytes(json.dumps(body).encode())
        self.assertIn("X 中点", self.assert_code("INVALID_AUDIT_REPORT", self.reader.cam_verify_audit_json,
                                                self.path))

    def test_writer_rejects_nonmatching_hash_proof_islands_and_limits_before_write(self):
        before = self.c.get_document()
        args = self.args([self.large])
        for invalid, code in (
            (args | {"plan_hash": "0"*64}, "PREVIEW_MISMATCH"),
            (args | {"expected_revision": args["expected_revision"] - 1}, "STALE_DOCUMENT"),
            (self.args([self.large, self.small], SPEC | {"mode": "annular_pocket"}), "AUDIT_UNSUPPORTED"),
            (self.args([self.large, self.offset], SPEC | {"mode": "eccentric_pocket"}), "AUDIT_UNSUPPORTED"),
        ):
            self.assert_code(code, self.c.cam_export_audit_json, self.path, **invalid)
        for name, value, code in (
            ("engraving.cam_audit.MAX_REPORT_ROWS", 70, "AUDIT_REPORT_LIMIT"),
            ("engraving.storage.MAX_AUDIT_REPORT_BYTES", 128, "AUDIT_REPORT_LIMIT"),
            ("engraving.cam_audit.audit_report", lambda _: {"mode": "round_pocket"}, "INVALID_AUDIT_REPORT"),
        ):
            with self.subTest(name=name), patch(name, value):
                self.assert_code(code, self.c.cam_export_audit_json, self.path, **args)
                self.assertEqual(list(self.workspace.iterdir()), [])
        with patch("engraving.storage.os.fsync", side_effect=OSError("write failed")):
            self.assert_code("IO_ERROR", self.c.cam_export_audit_json, self.path, **args)
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.assertEqual(self.c.get_document(), before)
