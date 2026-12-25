"""Saved, identical local point frames remain interpretable in different design frames."""

import asyncio
from dataclasses import replace
import json
from struct import pack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QLineEdit

from engraving import cam
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s20_relief_process import grid_at, specification
import test_s22_playback_desktop as gui

_SPACING = {"sample_spacing_mm": [1.25, .94]}
_INSPECT = "inspect_relief_playback"
_READ = "read_relief_playback_frame"


class RasterWorkFrameTests(unittest.TestCase):
    base = gui.S22PlaybackDesktopTests
    setUp, install, save, state = base.setUp, base.install, base.save, base.state
    action, open, review, choose, button = base.action, base.open, base.review, base.choose, base.button
    control = staticmethod(base.control)
    def call(self, name, args, *, error=False):
        def dispatch(workspace, tool, arguments):
            payload = json.dumps({"tool": tool, "arguments": arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), payload)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                return (await make_server(self.root).call_tool(name, args)).structured_content

        body = asyncio.run(run())
        if error:
            self.assertFalse(body["ok"], body)
            return body["error"]
        self.assertTrue(body["ok"], body)
        return body["result"]

    @classmethod
    def setUpClass(cls):
        cls.base.setUpClass()
        cls.app = cls.base.app

    def mcp(self, name, *, error=False, **values):
        return self.call(name, self.c.guard() | values, error=error)

    def declared(self):
        grids, jobs = [], []
        for i, (shift, datum, add, safe) in enumerate((
                ((0., 0.), -27.125, 0., 2.75), ((582345.125, -471225.375), -3.75, 5., 3.375))):
            base = grid_at(shift)
            grid = replace(base, id=f"same-name-{i}", name="同名原平面", z_datum_mm=datum,
                           elevations=pack("<f", 5.25 + add) * base.count)
            spec = specification(shift)
            spec["setup"]["frame"]["design_height_at_stock_top_mm"] += add
            spec["setup"]["safety_z_mm"] = safe
            grids.append(grid)
            jobs.append(spec)
        self.install(*grids)
        operations = [self.save(grid, setup, f"原名配方-{i}")
                      for i, (grid, setup) in enumerate(zip(grids, jobs, strict=True))]
        self.mcp("save_project_as", path="相同样点不同图纸坐标.cad.json")
        self.mcp("open_project", path="相同样点不同图纸坐标.cad.json")
        archived = json.loads((self.root / "相同样点不同图纸坐标.cad.json").read_bytes())
        self.assertEqual(archived["schema_version"], 10)
        self.assertEqual([row["id"] for row in archived["cam_operations"]], operations)
        self.assertEqual([row["z_datum_mm"] for row in archived["height_grids"]], [-27.125, -3.75])
        return grids, jobs, operations

    def test_reopen_mcp_and_actual_raster_ui_link_identical_samples_to_their_verified_work_frames(self):
        grids, jobs, operations = self.declared()
        before = self.state()
        summaries, points, checked_origin = [], [], []
        dialog = self.open()
        view = self.review(dialog)
        self.assertTrue(view.work_frame.isHidden())
        for i, (grid, job, oid) in enumerate(zip(grids, jobs, operations, strict=True)):
            with self.subTest(grid=grid.id):
                params = job["setup"]
                frame = params["frame"]
                datum = self.call("get_height_grid", {"document_id": self.c.document.id, "grid_id": grid.id, "limit": 1})
                self.assertEqual((datum["z_datum_mm"], datum["name"]), (grid.z_datum_mm, grid.name))
                self.assertNotEqual(datum["z_datum_mm"], frame["design_height_at_stock_top_mm"])
                native = self.mcp("cam_read_relief_process", operation_id=oid, limit=1)
                self.assertEqual(native["units"], "mm")
                self.assertEqual(native["setup"]["frame"], frame)
                self.assertEqual(native["setup"]["safety_z_mm"], params["safety_z_mm"])
                action = native["steps"][0]
                self.assertEqual(action["start_mm"][2], params["safety_z_mm"])
                self.assertEqual(action["motion"], "approach")

                query = {"operation_id": oid, "spec": _SPACING}
                summary = self.mcp(_INSPECT, **query)
                request = query | {"playback_hash": summary["playback_hash"]}
                first = self.mcp(_READ, **request, frame_index=0, limit=3)
                end = self.mcp(_READ, **request, frame_index=summary["frame_count"]-1, limit=100)
                self.assertEqual(summary["source_plan_hash"], native["plan_hash"])
                for report in (summary, first, end):
                    self.assertEqual(report["work_frame"], frame)
                    self.assertEqual(report["safety_z_mm"], params["safety_z_mm"])
                    self.assertEqual(report["units"], "mm")
                    self.assertFalse(report["coverage_verified"])
                    self.assertFalse(report["physical_verified"])
                suffix = self.mcp(_READ, **request, frame_index=summary["frame_count"]-1, offset=3, limit=4)
                self.assertEqual(suffix["work_frame"], frame)
                self.assertEqual(suffix["samples"], end["samples"][3:7])
                self.assertTrue(all(row["z_mm"] == 0. for row in first["samples"]))
                self.assertEqual(end["frame"]["min_z_mm"], -4.75)
                self.assertEqual(frame["z_zero"], "stock_top")
                self.assertEqual(frame["design_height_at_stock_top_mm"]-4.75, 5.25+5*i)
                points.append(end["samples"])
                summaries.append(summary)

                self.choose(dialog, oid, spec=_SPACING)
                self.assertTrue(view.work_frame.isHidden())
                with patch.object(self.c, "_relief_playback_snapshot", wraps=self.c._relief_playback_snapshot) as solve:
                    self.button(dialog, "Prepare").click()
                    self.assertEqual(view.snapshot.summary(), summary)
                    self.assertEqual(view.snapshot.page(summary["frame_count"]-1, 0, 100), end)
                    ctx = view.work_frame.text()
                    self.assertFalse(view.work_frame.isHidden())
                    self.assertIn(str(tuple(frame["origin_drawing_xy_mm"])), ctx)
                    self.assertIn(f"工件 Z=0 对应设计 Z={frame['design_height_at_stock_top_mm']} mm", ctx)
                    self.assertIn(f"虚拟安全面：工件 Z={params['safety_z_mm']} mm", ctx)
                    self.assertNotIn(str(grid.z_datum_mm), ctx)
                    view.frames.setCurrentIndex(summary["frame_count"]-1)
                    self.assertEqual(view.work_frame.text(), ctx)
                    solve.assert_called_once()
                frozen = view.snapshot
                # Independent reconstruction of the legacy generation digest:
                # the newly shown work frame is already bound by source_plan_hash.
                legacy_digest = cam.canonical_digest({
                    "schema": 1, "scope": summary["scope"], "source_plan_hash": native["plan_hash"],
                    "spacing": _SPACING["sample_spacing_mm"],
                    "axes": [list(map(float, frozen.x_axis)), list(map(float, frozen.y_axis))],
                    "frames": summary["frames"]})
                self.assertEqual(summary["playback_hash"], legacy_digest)
                self.assertEqual(self.mcp(_READ, **(request | {"playback_hash": legacy_digest}),
                                          frame_index=0, limit=3), first)

                sample = end["samples"][0]
                checked_origin.append(tuple(a+b for a, b in zip(sample["xy_mm"], frame["origin_drawing_xy_mm"], strict=True)))
                step = dialog.findChild(QLineEdit, "reliefPlaybackSpacingX")
                step.setText(".97")
                self.assertTrue(view.work_frame.isHidden())
                self.assertEqual(view.work_frame.text(), "")
                self.assertIsNone(view.snapshot)
        self.assertEqual(points[0], points[1])
        self.assertEqual(summaries[0]["frames"], summaries[1]["frames"])
        self.assertNotEqual(checked_origin[0], checked_origin[1])
        self.assertNotEqual(summaries[0]["playback_hash"], summaries[1]["playback_hash"])
        self.assertEqual(self.state(), before)
        dialog.reject()
        older = summaries[1]["playback_hash"]
        stale = self.mcp(_READ, operation_id=operations[1], spec=_SPACING, frame_index=0,
                         playback_hash=summaries[0]["playback_hash"], error=True)
        self.assertEqual(stale["code"], "PREVIEW_MISMATCH")
        self.assertNotIn("work_frame", stale)
        self.mcp("open_project", path="相同样点不同图纸坐标.cad.json")  # Same saved bytes, new document identity.
        stale = self.mcp(_READ, operation_id=operations[1], spec=_SPACING, frame_index=0, playback_hash=older, error=True)
        self.assertEqual(stale["code"], "PREVIEW_MISMATCH")
        self.assertNotIn("samples", stale)
