"""The same offline scans must be auditable live and after file handoff."""

import asyncio
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_corner_pocket import L, SPEC as CORNER
from test_notched_pocket import U, SPEC as NOTCHED


class CutoutAuditTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def setup_preview(self, points, spec):
        c = Commands()
        eid = c.create_polyline(points, True, **c.guard())["entity_id"]
        args = {"entity_ids": [eid], "spec": spec, **c.guard()}
        path = self.root / (spec["mode"] + ".cam-audit.json")
        return c, args | {"plan_hash": c.cam_preview(**args)["plan_hash"]}, path

    def refuses(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        return str(exc.exception)

    def test_live_pages_export_and_independent_verify_agree_for_u_and_l(self):
        for points, spec in ((U, NOTCHED), (L, CORNER)):
            with self.subTest(mode=spec["mode"]):
                c, args, path = self.setup_preview(points, spec)
                initial = c.get_document()
                c.on_change = lambda: self.fail("audit modified the project")
                receipt = c.cam_export_audit_json(path, **args)
                raw = path.read_bytes()
                report = json.loads(raw)
                self.assertEqual(report["plan_hash"], args["plan_hash"])
                self.assertEqual(report["mode"], spec["mode"])
                self.assertEqual(report["work_origin_mm"], spec["work_origin_mm"])
                self.assertEqual([group["z_mm"] for group in report["levels"]], [-1, -2, -2.5])
                baseline, last = None, None
                for i, level in enumerate(report["levels"]):
                    signature, rows_by_y = [], defaultdict(list)
                    for j, item in enumerate(level["paths"]):
                        self.assertEqual((item["entity_id"], item["role"], item["side"], item["closed"]),
                                         (args["entity_ids"][0], "pocket_scan", "inside", False))
                        first = c.cam_audit(**args, level_index=i, path_index=j, limit=2)
                        second = c.cam_audit(**args, level_index=i, path_index=j, offset=first["next_offset"])
                        self.assertIsNone(second["next_offset"])
                        self.assertEqual(item["rows"], first["rows"] + second["rows"])
                        self.assertEqual(item["stock_sweep"], first["stock_sweep"])
                        for row in item["rows"]:
                            if last is not None:
                                self.assertEqual(last, row["start_mm"])
                            last = row["end_mm"]
                        cut, = (row for row in item["rows"] if row["motion"] == "cut")
                        a, b = cut["start_mm"], cut["end_mm"]
                        self.assertEqual((cut["geometry"], a[1:], b[1:]),
                                         ("line", [a[1], level["z_mm"]], [a[1], level["z_mm"]]))
                        self.assertAlmostEqual(item["cut_length_mm"], abs(a[0]-b[0]))
                        signature.append((a[:2], b[:2]))
                        rows_by_y[a[1]].append(item)
                    if baseline is None:
                        baseline = signature
                    self.assertEqual(signature, baseline)
                    if points is U:
                        split_rows = [items for y, items in rows_by_y.items() if y >= 7]
                        self.assertTrue(split_rows)
                        for pair in split_rows:
                            self.assertEqual(len(pair), 2)
                            travel = pair[1]["rows"][0]
                            self.assertEqual((travel["motion"], travel["start_mm"][2], travel["end_mm"][2]),
                                             ("travel", 6, 6))
                            x0, x1 = sorted((travel["start_mm"][0], travel["end_mm"][0]))
                            self.assertLessEqual(x0, 8)
                            self.assertGreaterEqual(x1, 32)
                    else:
                        self.assertTrue(all(len(items) == 1 for items in rows_by_y.values()))
                reader = Commands()
                verify = reader.cam_verify_audit_json(path, receipt["sha256"])
                self.assertTrue(verify["sha256_matches"])
                self.assertEqual((verify["row_count"], verify["level_count"], verify["path_count"]),
                                 (receipt["row_count"], 3, len(baseline) * 3))
                self.assertFalse(reader.cam_verify_audit_json(path, "0" * 64)["sha256_matches"])
                self.assertEqual(c.get_document(), initial)
                self.assertEqual(c.cam_list(c.document.id)["operations"], [])
                self.refuses("OUTPUT_EXISTS", c.cam_export_audit_json, path, **args)
                self.assertEqual(path.read_bytes(), raw)

    def test_rejects_forged_scan_shape_path_metadata_and_layer_order(self):
        c, args, path = self.setup_preview(L, CORNER)
        c.cam_export_audit_json(path, **args)
        report = json.loads(path.read_bytes())

        def reverse_last_cut(p):
            travel, approach, cut, retract = p["rows"]
            a, b = cut["start_mm"], cut["end_mm"]
            travel["end_mm"] = [*b[:2], 6]
            approach.update(start_mm=[*b[:2], 6], end_mm=b)
            cut.update(start_mm=b, end_mm=a)
            retract.update(start_mm=a, end_mm=[*a[:2], 6])

        def split_last_cut(p):
            travel, approach, cut, retract = p["rows"]
            a, b = cut["start_mm"], cut["end_mm"]
            mid = [(a[0] + b[0]) / 2, *a[1:]]
            first = cut | {"end_mm": mid}
            second = cut | {"row_index": 3, "start_mm": mid}
            p["rows"] = [travel, approach, first, second, retract | {"row_index": 4}]
            p["total_rows"] += 1

        def turn_last_cut_diagonal(p):
            p["rows"][2]["end_mm"][1] -= 1

        for reason, change in (
            ("角色", lambda p: p.update(role="outer")),
            ("角色", lambda p: p.update(side="none")),
            ("角色", lambda p: p.update(closed=True)),
            ("同一边界", lambda p: p.update(entity_id="another-boundary")),
            ("不连续", lambda p: p["rows"][0]["start_mm"].__setitem__(0, 999)),
            ("安全平面", lambda p: p["rows"][0]["end_mm"].__setitem__(2, 5)),
            ("切削动作深度", lambda p: p["rows"][2]["end_mm"].__setitem__(2, -8)),
            ("水平直线", turn_last_cut_diagonal),
            ("恰有一个", split_last_cut),
            ("扫掠边界", lambda p: p["stock_sweep"]["swept_bounds_mm"].__setitem__(0, -900)),
            ("与第一层", reverse_last_cut),
        ):
            with self.subTest(change=change):
                edited = deepcopy(report)
                change(edited["levels"][-1]["paths"][-1])
                payload = json.dumps(edited).encode()
                path.write_bytes(payload)
                self.assertIn(reason, self.refuses("INVALID_AUDIT_REPORT", Commands().cam_verify_audit_json, path))
                self.assertEqual(path.read_bytes(), payload)

        edited = deepcopy(report)
        paths = edited["levels"][-1]["paths"]
        paths[-2], paths[-1] = paths[-1], paths[-2]
        last = paths[-3]["rows"][-1]["end_mm"]
        for index, p in enumerate(paths[-2:], len(paths) - 2):
            travel, approach, _, retract = p["rows"]
            travel.update(start_mm=last, end_mm=approach["start_mm"])
            p["path_index"] = index
            last = retract["end_mm"]
        self.assertTrue(all(p["rows"][0]["start_mm"] != p["rows"][0]["end_mm"] for p in paths[-2:]))
        path.write_text(json.dumps(edited), encoding="utf-8")
        self.assertIn("顺序与第一层不一致",
                      self.refuses("INVALID_AUDIT_REPORT", Commands().cam_verify_audit_json, path))

    def test_first_layer_rejects_split_corner_and_reordered_notch_scans(self):
        c, args, path = self.setup_preview(U, NOTCHED | {"depth_mm": 1})
        c.cam_export_audit_json(path, **args)
        report = json.loads(path.read_bytes())
        reader = Commands()
        before = reader.get_document()
        paths = report["levels"][0]["paths"]
        ys = [p["rows"][-2]["start_mm"][1] for p in paths]
        split = next(i for i in range(1, len(paths)) if ys[i] == ys[i - 1])

        for case, swap in (("split L", None), ("descending Y", (1, 3)),
                           ("reversed row direction", (1, 2)), ("reversed U spans", (split - 1, split))):
            with self.subTest(case=case):
                changed = deepcopy(report)
                if swap is None:
                    changed["mode"] = "corner_pocket"
                else:
                    i, j = swap
                    edited = changed["levels"][0]["paths"]
                    edited[i], edited[j] = edited[j], edited[i]
                    # Keep indexing and every travel connected so only raster order is wrong.
                    for index, item in enumerate(edited[1:], 1):
                        item["path_index"] = index
                        item["rows"][0]["start_mm"] = edited[index - 1]["rows"][-1]["end_mm"]
                raw = json.dumps(changed).encode()
                path.write_bytes(raw)
                self.refuses("INVALID_AUDIT_REPORT", reader.cam_verify_audit_json, path)
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(reader.get_document(), before)

    def test_side_opening_does_not_require_split_rows(self):
        c, args, path = self.setup_preview([(y, x) for x, y in U], NOTCHED)
        receipt = c.cam_export_audit_json(path, **args)
        verified = Commands().cam_verify_audit_json(path, receipt["sha256"])
        self.assertTrue(verified["sha256_matches"])

    def test_typed_commands_refuse_unbound_or_unverifiable_reports(self):
        c, args, path = self.setup_preview(U, NOTCHED)
        before = c.get_document()
        self.refuses("PREVIEW_MISMATCH", c.cam_audit, **(args | {"plan_hash": "0" * 64}),
                     level_index=0, path_index=0)
        self.refuses("PREVIEW_MISMATCH", c.cam_export_audit_json, path,
                     **(args | {"spec": NOTCHED | {"safety_z_mm": 12}}))
        self.refuses("AUDIT_UNSUPPORTED", c.cam_export_audit_json, path,
                     **(args | {"spec": NOTCHED | {"mode": "convex_pocket"}}))
        with patch("engraving.cam_audit.MAX_REPORT_ROWS", 6):
            self.refuses("AUDIT_REPORT_LIMIT", c.cam_export_audit_json, path, **args)
        with patch("engraving.cam_audit.audit_report", return_value={"mode": "notched_pocket"}):
            self.refuses("INVALID_AUDIT_REPORT", c.cam_export_audit_json, path, **args)
        self.assertEqual(list(self.root.iterdir()), [])

        server = make_server(self.root)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, fields:
                       {"ok": True, "result": c.call_local(tool, fields, ws)}):
                async def call(name, **params):
                    result = await server.call_tool(name, params)
                    return result.structured_content["result"]

                page = await call("cam_audit", **args, level_index=0, path_index=0, limit=2)
                written = await call("cam_export_audit_json", **args, output_path=path.name)
                verified = await call("cam_verify_audit_json", path=path.name, expected_sha256=written["sha256"])
                self.assertEqual((verified["mode"], verified["sha256_matches"]), ("notched_pocket", True))
                saved_rows = json.loads(path.read_bytes())["levels"][0]["paths"][0]["rows"]
                self.assertEqual(page["rows"], saved_rows[:2])

        asyncio.run(run())
        self.assertEqual(c.get_document(), before)
