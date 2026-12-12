"""Independent edge-distance and command checks for a single rectangular notch."""
import asyncio
from collections import defaultdict
import json
from math import hypot, sqrt
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server

U = [(0, 0), (60, 0), (60, 40), (40, 40), (40, 12), (20, 12), (20, 40), (0, 40)]
SPEC = dict(mode="notched_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[-100, -100, 100, 100],
            work_origin_mm=[10, 5])


def distance_to_edge(start, end, a, b):
    # Minimum separation of two closed axis-aligned segments, not just
    # distances between sampled points or endpoint pairs.
    left, right = sorted((start[0], end[0]))
    low_x, high_x = sorted((a[0], b[0]))
    low_y, high_y = sorted((a[1], b[1]))
    return hypot(max(low_x - right, left - high_x, 0),
                 max(low_y - start[1], start[1] - high_y, 0))


class NotchedPocketTests(unittest.TestCase):
    def add(self, c, vertices=U, closed=True):
        return c.create_polyline(vertices, closed, **c.guard())["entity_id"]

    def test_split_rows_and_layers_stay_clear_in_all_orientations(self):
        oriented = [
            (U, SPEC),
            ([(60-y, x) for x, y in U], SPEC),
            ([(60-x, 40-y) for x, y in U[::-1]], SPEC),
            ([(y, 60-x) for x, y in U[3:] + U[:3]], SPEC),
            ([(x + 998800.123, y - 998800.456) for x, y in U],
             {**SPEC, "work_origin_mm": [998810.123, -998795.456]}),
        ]
        for i, (vertices, spec) in enumerate(oriented):
            with self.subTest(case=i):
                c = Commands()
                border = self.add(c, vertices)
                result = c.cam_preview([border], spec, **c.guard())
                self.assertEqual(result["verification"], "analytic_2d_notched_pocket_clearance")
                self.assertEqual(result["scope"], "offline_preview_only")
                self.assertEqual([l["z_mm"] for l in result["levels"]], [-1, -2, -2.5])
                last = None
                rows = defaultdict(list)
                for level in result["levels"]:
                    for path in level["paths"]:
                        start, end = (path["centerline"][k] for k in ("start", "end"))
                        self.assertEqual(start[1], end[1])
                        self.assertEqual(start[0] < end[0], path["scan_row"] % 2 == 0)
                        xy = [tuple(v + o for v, o in zip(p, spec["work_origin_mm"])) for p in (start, end)]
                        for a, b in zip(vertices, vertices[1:] + vertices[:1]):
                            self.assertGreaterEqual(distance_to_edge(*xy, a, b), 2)
                        travel = [] if last is None else [
                            {"kind": "travel", "from_mm": [*last, 6], "to_mm": [*start, 6]}
                        ]
                        z = level["z_mm"]
                        self.assertEqual(path["motions"], travel + [
                            {"kind": "approach", "from_mm": [*start, 6], "to_mm": [*start, z]},
                            {"kind": "cut", "z_mm": z},
                            {"kind": "retract", "from_mm": [*end, z], "to_mm": [*end, 6]},
                        ])
                        last = end
                        if z == -1:
                            rows[start[1]].append(sorted((start[0], end[0])))
                self.assertLessEqual(max(b-a for a, b in zip(rows, list(rows)[1:])), 3)
                if i == 0:
                    self.assertAlmostEqual(rows[min(rows)][0][0], -8, places=5)
                    self.assertAlmostEqual(rows[min(rows)][0][1], 48, places=5)
                    self.assertEqual(len(rows[min(rows)]), 1)
                    for y, spans in rows.items():
                        if y >= 7:  # notch starts at work Y = 12 - 5
                            self.assertEqual(len(spans), 2)
                            left, right = sorted(spans)
                            self.assertLessEqual(left[1], 8)
                            self.assertGreaterEqual(right[0], 32)

    def test_round_tool_clearance_at_reentrant_corners(self):
        c = Commands()
        border = self.add(c)
        result = c.cam_preview([border], {**SPEC, "stepover_mm": 2}, **c.guard())
        segments = [p["centerline"] for p in result["levels"][0]["paths"]
                    if 5 < p["centerline"]["start"][1] < 7]
        self.assertEqual(len(segments), 2)
        # The notch floor is Y=7 in work coordinates. Just below it the
        # exclusion is rounded, not an infinite square-corner extension.
        y = segments[0]["start"][1]
        dx = sqrt(4 - (7-y)**2)
        left, right = sorted(sorted([s["start"][0], s["end"][0]]) for s in segments)
        self.assertAlmostEqual(left[1], 10 - dx, places=5)
        self.assertAlmostEqual(right[0], 30 + dx, places=5)

    def test_rejects_invalid_or_insufficient_regions_without_editing(self):
        c = Commands()
        good = self.add(c)
        mixed = c.create_circle((4, 4), 1, **c.guard())["entity_id"]
        other = [
            self.add(c, U, False),
            self.add(c, U[:4] + [(39, 12)] + U[5:]),
            self.add(c, U[:2] + [U[3], U[2]] + U[4:]),
            self.add(c, U[:5] + [U[4]] + U[6:]),
            self.add(c, U[:4] + [(40, 12, 0.1)] + U[5:]),
            self.add(c, U[:6] + [(0, 40)] + U[7:]),
            self.add(c, U[:4] + [(40, 4), (20, 4)] + U[6:]),
            self.add(c, U[:5] + [(4, 12), (4, 40)] + U[7:]),
            self.add(c, [(x + 1_000_001, y) for x, y in U]),
        ]
        before = c.get_document()
        for ids, spec, code in (
            *[([bad], SPEC, "NOTCHED_POCKET_REQUIRED") for bad in other[:6]],
            *[([bad], SPEC, "POCKET_CLEARANCE") for bad in other[6:8]],
            ([other[8]], SPEC, "TOO_COMPLEX"),
            ([good, mixed], SPEC, "NOTCHED_POCKET_SELECTION"),
            ([good], {**SPEC, "stock_bounds_mm": [-9, -5, 50, 35]}, "OUT_OF_BOUNDS"),
            ([good], {**SPEC, "work_origin_mm": [2_000_000, 0]}, "TOO_COMPLEX"),
            ([good], {**SPEC, "stepover_mm": 0.05}, "TOO_COMPLEX"),
            ([good], {**SPEC, "mode": "pocket_raster"}, "POCKET_RECTANGLE_REQUIRED"),
            ([good], {**SPEC, "mode": "convex_pocket"}, "CONVEX_POCKET_REQUIRED"),
        ):
            with self.subTest(ids=ids, spec=spec):
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_preview(ids, spec, **c.guard())
                self.assertEqual(exc.exception.code, code)
                self.assertEqual(c.get_document(), before)

    def test_mcp_cli_and_reopened_operation(self):
        c = Commands()
        border = self.add(c)
        spec = {**SPEC, "stock_bounds_mm": [-10, -5, 50, 35]}
        args = {"entity_ids": [border], "spec": spec, **c.guard()}
        expected = c.cam_preview(**args)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            async def run():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                           {"ok": True, "result": c.call_local(name, payload, ws)}):
                    server = make_server(root)
                    inspection = await server.call_tool("cam_inspect", {
                        "entity_ids": [border], "mode": "notched_pocket", **c.guard()})
                    contour = inspection.structured_content["result"]["contours"]
                    self.assertEqual(contour, [{"entity_id": border, "role": "pocket_boundary",
                                                "closed": True, "nesting_depth": 0}])
                    result = await server.call_tool("cam_preview", args)
                    self.assertEqual(result.structured_content["result"], expected)
                    result = await server.call_tool("cam_commit", {
                        **args, "plan_hash": expected["plan_hash"], "request_id": "notch"})
                    return result.structured_content["result"]["operation_id"]

            op_id = asyncio.run(run())
            drawing, settings = root / "notch.cad.json", root / "preview.json"
            c.save_project_as(drawing, **c.guard())
            settings.write_text(json.dumps(spec), encoding="utf-8")
            original = drawing.read_bytes()
            output = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                              "--drawing", drawing.name, "--settings", settings.name,
                                              "--all-entities"], timeout=30)
            self.assertEqual(json.loads(output)["levels"], expected["levels"])
            self.assertEqual(drawing.read_bytes(), original)
            reopened = Commands()
            reopened.open_project(drawing, **reopened.guard())
            self.assertEqual(reopened.cam_get(reopened.document.id, op_id)["preview"]["levels"],
                             expected["levels"])
