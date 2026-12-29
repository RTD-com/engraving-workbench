import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters
from PySide6.QtGui import QImage
import ezdxf

from fixture_support import BAMBOO_DXF, NATIVE_BAMBOO_JDP, bamboo_or_sample_dxf, require_local_fixtures
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError


# The MCP client filters inherited environment variables. Both children
# must exercise this checkout even when another worktree is installed.
BRIDGE_SOURCE = str(Path(__file__).resolve().parents[1] / "src")


class BridgeTests(unittest.TestCase):
    @asynccontextmanager
    async def desktop_bridge(self):
        with tempfile.TemporaryDirectory(prefix="engraving-") as folder:
            workspace = Path(folder)
            parameters = StdioServerParameters(
                command=sys.executable,
                args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", folder],
                cwd=folder, env={"PYTHONPATH": BRIDGE_SOURCE},
            )
            async with Client(parameters, mode="legacy", read_timeout_seconds=30) as client:
                process = subprocess.Popen(
                    [sys.executable, "-B", "-X", "utf8", "-m", "engraving.desktop", "--workspace", folder],
                    cwd=folder, env={**os.environ, "PYTHONPATH": BRIDGE_SOURCE, "QT_QPA_PLATFORM": "offscreen"},
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                )
                try:
                    for _ in range(40):
                        reply = await client.call_tool("get_document", {})
                        if reply.structured_content and reply.structured_content["ok"]:
                            break
                        if process.poll() is not None:
                            self.fail(process.stderr.read().decode("utf-8", errors="replace"))
                        await asyncio.sleep(0.15)
                    else:
                        self.fail("Desktop did not accept the local MCP connection")
                    yield client, workspace, reply.structured_content["result"]
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.communicate(timeout=10)

    @asynccontextmanager
    async def trace_bridge(self):
        async with self.desktop_bridge() as (client, workspace, document):
            image = QImage(96, 64, QImage.Format.Format_RGB32)
            image.fill(0xFFFFFFFF)
            for y in (16, 40):
                for x in range(10, 80):
                    image.setPixel(x, y, 0xFF000000)
            self.assertTrue(image.save(str(workspace / "trace.png")))
            yield client, workspace, document

    async def bridge_reply(self, client, name, **arguments):
        reply = await client.call_tool(name, arguments)
        self.assertIsNotNone(reply.structured_content, reply)
        return reply.structured_content

    async def bridge_ok(self, client, name, **arguments):
        reply = await self.bridge_reply(client, name, **arguments)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def wait_for_trace(self, client, job_id, status):
        for _ in range(80):
            job = await self.bridge_ok(client, "get_image_trace", job_id=job_id)
            if job["status"] == status:
                return job
            self.assertIsNone(job["error"], job)
            await asyncio.sleep(0.05)
        self.fail(job)

    def test_cam_preview_and_commit_over_desktop_stdio(self):
        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
                entity = await self.bridge_ok(client, "create_circle", center_mm=[5.0, 5.0],
                                              radius_mm=2.0, **guard)
                guard["expected_revision"] = entity["revision"]
                ids = [entity["entity_id"]]
                spec = dict(mode="closed_profile", tool_diameter_mm=2.0, depth_mm=2.0,
                            max_stepdown_mm=1.0, safety_z_mm=4.0, stock_bounds_mm=[0.0, 0.0, 10.0, 10.0])
                prior = await self.bridge_ok(client, "get_document")
                preview = await self.bridge_ok(client, "cam_preview", entity_ids=ids, spec=spec, **guard)
                self.assertEqual(preview["levels"][0]["paths"][0]["centerline"]["radius"], 3.0)
                output = "bridge.cam-audit.json"
                archive = await self.bridge_ok(client, "cam_export_audit_json", output_path=output,
                                               entity_ids=ids, spec=spec, plan_hash=preview["plan_hash"], **guard)
                data = json.loads((workspace / output).read_bytes())
                self.assertEqual((data["scope"], data["plan_hash"]), ("offline_preview_only", preview["plan_hash"]))
                self.assertEqual(data["row_count"], archive["row_count"])
                self.assertAlmostEqual(data["levels"][0]["paths"][0]["rows"][1]["radius_mm"], 3)
                verified = await self.bridge_ok(client, "cam_verify_audit_json", path=output,
                                                expected_sha256=archive["sha256"])
                self.assertEqual(verified["row_count"], archive["row_count"])
                self.assertIs(verified["sha256_matches"], True)
                self.assertEqual(await self.bridge_ok(client, "get_document"), prior)
                commit = await self.bridge_ok(client, "cam_commit", entity_ids=ids, spec=spec,
                                             plan_hash=preview["plan_hash"], request_id="bridge-cam", **guard)
                saved = await self.bridge_ok(client, "cam_get", document_id=initial["document_id"],
                                            operation_id=commit["operation_id"])
                self.assertFalse(saved["stale"])
                self.assertEqual(saved["preview"]["levels"], preview["levels"])

        asyncio.run(exercise())

    def test_drill_audit_through_desktop_stdio(self):
        from functools import partial
        from test_drill_audit import exercise_drill_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                await exercise_drill_audit(self, partial(self.bridge_ok, client), workspace, initial)

        asyncio.run(exercise())

    def test_drill_audit_report_through_desktop_stdio(self):
        from test_drill import SPEC

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
                hole = await self.bridge_ok(client, "create_circle", center_mm=[20, 15], radius_mm=2, **guard)
                args = guard | {"expected_revision": hole["revision"], "entity_ids": [hole["entity_id"]],
                                "spec": SPEC}
                preview = await self.bridge_ok(client, "cam_preview", **args)
                bound = args | {"plan_hash": preview["plan_hash"]}
                path = "single-hole.cam-audit.json"
                receipt = await self.bridge_ok(client, "cam_export_audit_json", output_path=path, **bound)
                verified = await self.bridge_ok(client, "cam_verify_audit_json", path=path,
                                                expected_sha256=receipt["sha256"])
                self.assertEqual((verified["mode"], verified["row_count"], verified["sha256_matches"]),
                                 ("drill_points", 6, True))
                page = await self.bridge_ok(client, "cam_audit", **bound, level_index=2, path_index=0)
                saved = json.loads((workspace / path).read_bytes())
                self.assertEqual(saved["levels"][2]["paths"][0]["rows"], page["rows"])

        asyncio.run(exercise())

    def test_rectangle_audit_through_desktop_stdio(self):
        from functools import partial
        from test_rectangle_audit import exercise_rectangle_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                await exercise_rectangle_audit(self, partial(self.bridge_ok, client), workspace, initial)

        asyncio.run(exercise())

    def test_rectangle_archive_through_desktop_stdio(self):
        from functools import partial
        from test_rectangle_audit_report import exercise_rectangle_archive

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                await exercise_rectangle_archive(self, partial(self.bridge_ok, client), workspace, initial)

        asyncio.run(exercise())

    def test_round_pocket_audit_through_desktop_stdio(self):
        from functools import partial
        from test_round_pocket_audit import exercise_round_pocket_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                await exercise_round_pocket_audit(self, partial(self.bridge_ok, client), workspace, initial)

        asyncio.run(exercise())

    def test_round_archive_through_desktop_stdio(self):
        from functools import partial
        from test_round_pocket_audit_report import exercise_round_archive

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                await exercise_round_archive(self, partial(self.bridge_ok, client), workspace, initial)

        asyncio.run(exercise())

    def test_mixed_wood_sample_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_wood_sample_roundtrip import exercise_mixed_wood_sample

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_wood_sample(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_circle_island_audit_through_desktop_stdio(self):
        from functools import partial
        from test_circle_island_audit import exercise_circle_island_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_circle_island_audit(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_two_circle_islands_audit_through_desktop_stdio(self):
        from functools import partial
        from test_two_circle_islands_audit import exercise_two_circle_islands

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_two_circle_islands(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_two_circle_islands_archive_through_desktop_stdio(self):
        from functools import partial
        from test_two_circle_islands_audit_report import exercise_two_island_archive

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_two_island_archive(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_circle_island_archive_through_desktop_stdio(self):
        from functools import partial
        from test_circle_island_audit_report import exercise_circle_island_archive

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_circle_island_archive(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_cam_setup_preflight_through_desktop_stdio(self):
        from functools import partial
        from test_cam_setup import exercise_setup

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_setup(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_part_measurements_through_desktop_stdio(self):
        from functools import partial
        from test_part_measurements import exercise_measurements

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_measurements(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_part_measurement_report_through_desktop_stdio(self):
        from functools import partial
        from test_part_measurement_report import exercise_measurement_report

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_measurement_report(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_part_measurement_verify_through_desktop_stdio(self):
        from functools import partial
        from test_part_measurement_verify import exercise_measurement_verify

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_measurement_verify(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_layer_blockers_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_layer_blockers import exercise_layer_blockers

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_layer_blockers(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_primitive_comparison_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_compare import exercise_primitive_comparison

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_primitive_comparison(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_arc_comparison_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_arc_compare import exercise_arc_comparison

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_arc_comparison(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_rounded_rectangle_comparison_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_rectangle import exercise_rounded_rectangle_comparison

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_rounded_rectangle_comparison(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_open_line_arc_chain_comparison_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_open_chain import exercise_open_chain

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_open_chain(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_rounded_reference_evidence_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_rounded_evidence import exercise_evidence

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_evidence(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_rounded_toolpath_binding_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_rounded_toolpath import exercise_round_binding

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_round_binding(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_on_line_arc_readback_through_desktop_stdio(self):
        from functools import partial
        from test_on_line_arc_readback import exercise_on_line_arc_readback

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_on_line_arc_readback(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_depth_recipe_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_depth_recipe import exercise_mixed_depth_recipe

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_depth_recipe(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_depth_review_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_depth_review import exercise_mixed_depth_review

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_depth_review(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_groove_width_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_groove_width import exercise_mixed_v_groove_width

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_groove_width(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_groove_target_width_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_groove_target_width import exercise_mixed_v_groove_target_width

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_groove_target_width(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_groove_width_check_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_groove_width_check import exercise_mixed_v_groove_width_check

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_groove_width_check(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_groove_width_span_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_groove_width_span import exercise_mixed_v_groove_width_span

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_groove_width_span(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_groove_width_batch_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_groove_width_batch import exercise_mixed_v_groove_width_batch

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_groove_width_batch(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_v_width_review_plan_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_v_width_review_plan import exercise_mixed_v_width_review_plan

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_v_width_review_plan(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_extended_chain_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_extended_chain import exercise_jdp_dxf_extended_chain

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_jdp_dxf_extended_chain(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_extended_trace_handoff_through_desktop_stdio(self):
        from functools import partial
        from test_extended_trace_handoff import exercise_extended_trace_handoff

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_extended_trace_handoff(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_extended_trace_depth_schedule_through_desktop_stdio(self):
        from functools import partial
        from test_extended_trace_depth_schedule import exercise_extended_trace_depth_schedule

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_extended_trace_depth_schedule(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_extended_trace_audit_through_desktop_stdio(self):
        from functools import partial
        from test_extended_trace_audit import exercise_extended_trace_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_extended_trace_audit(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_dxf_two_arc_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_dxf_two_arc_chain import exercise_jdp_dxf_two_arc

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_jdp_dxf_two_arc(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_capsule_polyline_preview_through_desktop_stdio(self):
        from test_capsule_polyline_preview import exercise_capsule_polyline_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_polyline_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_semicircle_preview_through_desktop_stdio(self):
        from test_capsule_semicircle_preview import exercise_capsule_semicircle_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_semicircle_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_line_arc_preview_through_desktop_stdio(self):
        from test_capsule_line_arc_preview import exercise_capsule_line_arc_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_line_arc_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_layer_workflow_through_desktop_stdio(self):
        from test_capsule_layer_workflow import exercise_capsule_layer_workflow

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_layer_workflow(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_layer_batch_through_desktop_stdio(self):
        from test_capsule_layer_batch import exercise_capsule_layer_batch

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_layer_batch(self, request, workspace)

        asyncio.run(exercise())

    def test_rounded_board_preview_through_desktop_stdio(self):
        from test_rounded_board_preview import exercise_rounded_board_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_rounded_board_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_rounded_board_engraving_through_desktop_stdio(self):
        from test_rounded_board_engrave import exercise_rounded_board_engraving

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_rounded_board_engraving(self, request, workspace)

        asyncio.run(exercise())

    def test_paired_plaque_verify_through_desktop_stdio(self):
        from test_paired_plaque_verify import exercise_paired_plaque_verify

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_paired_plaque_verify(self, request, workspace)

        asyncio.run(exercise())

    def test_paired_plaque_check_through_desktop_stdio(self):
        from test_paired_plaque_check import exercise_paired_plaque_check

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_paired_plaque_check(self, request, workspace)

        asyncio.run(exercise())

    def test_paired_plaque_review_through_desktop_stdio(self):
        from test_paired_plaque_review import exercise_paired_plaque_review

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_paired_plaque_review(self, request, workspace)

        asyncio.run(exercise())

    def test_paired_plaque_setup_through_desktop_stdio(self):
        from test_paired_plaque_setup import exercise_paired_plaque_setup

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_paired_plaque_setup(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_layer_review_through_desktop_stdio(self):
        from test_capsule_layer_review import exercise_capsule_layer_review

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_layer_review(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_layer_handoff_through_desktop_stdio(self):
        from test_capsule_layer_handoff import exercise_capsule_layer_handoff

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_layer_handoff(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_semicircle_handoff_through_desktop_stdio(self):
        from test_capsule_semicircle_handoff import exercise_capsule_semicircle_handoff

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_semicircle_handoff(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_multiline_preview_through_desktop_stdio(self):
        from test_capsule_multiline_preview import exercise_capsule_multiline_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_multiline_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_job_preview_through_desktop_stdio(self):
        from test_capsule_job_preview import exercise_capsule_job_preview

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_job_preview(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_resize_through_desktop_stdio(self):
        from test_capsule_resize import exercise_capsule_resize

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_resize(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_plate_audit_through_desktop_stdio(self):
        from functools import partial
        from test_capsule_plate_audit import exercise_capsule_plate_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_capsule_plate_audit(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_capsule_hole_move_through_desktop_stdio(self):
        from test_capsule_hole_move import exercise_capsule_hole_move

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_hole_move(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_clearance_through_desktop_stdio(self):
        from test_capsule_clearance import exercise_capsule_clearance

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_clearance(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_mounting_plate_through_desktop_stdio(self):
        from test_capsule_mounting_plate import exercise_capsule_mounting_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_mounting_plate(self, request, workspace)

        asyncio.run(exercise())

    def test_capsule_outline_through_desktop_stdio(self):
        from test_capsule_outline import exercise_capsule_outline

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                async def request(method, **args):
                    reply = await client.call_tool(method, args)
                    self.assertIsNotNone(reply.structured_content, reply)
                    return reply.structured_content
                await exercise_capsule_outline(self, request, workspace)

        asyncio.run(exercise())

    def test_two_arc_trace_handoff_through_desktop_stdio(self):
        from functools import partial
        from test_two_arc_trace_handoff import exercise_two_arc_trace_handoff

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_two_arc_trace_handoff(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_two_arc_trace_audit_through_desktop_stdio(self):
        from functools import partial
        from test_two_arc_trace_audit import exercise_two_arc_trace_audit

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_two_arc_trace_audit(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_two_arc_trace_depth_through_desktop_stdio(self):
        from functools import partial
        from test_two_arc_trace_depth import exercise_two_arc_trace_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_two_arc_trace_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_extended_mixed_trace_depth_through_desktop_stdio(self):
        from functools import partial
        from test_extended_mixed_trace_depth import exercise_extended_mixed_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_extended_mixed_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_trace_depth_profile_through_desktop_stdio(self):
        from functools import partial
        from test_mixed_trace_depth_profile import exercise_mixed_trace_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_mixed_trace_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_arc_depth_profile_through_desktop_stdio(self):
        from functools import partial
        from test_arc_depth_profile import exercise_arc_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_arc_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_polyline_depth_profile_through_desktop_stdio(self):
        from functools import partial
        from test_polyline_depth_profile import exercise_polyline_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_polyline_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_line_depth_profile_through_desktop_stdio(self):
        from functools import partial
        from test_line_depth_profile import exercise_line_depth

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_line_depth(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_open_source_audit_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_open_audit import exercise_open_source_binding

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_open_source_binding(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_jdp_open_cam_roundtrip_through_two_desktops(self):
        from functools import partial
        from test_jdp_open_cam_roundtrip import exercise_open_cam_roundtrip

        async def exercise():
            async with self.desktop_bridge() as (jdp, ws_a, _):
                async with self.desktop_bridge() as (dxf, ws_b, _):
                    await exercise_open_cam_roundtrip(self, partial(self.bridge_reply, jdp), ws_a,
                                                      partial(self.bridge_reply, dxf), ws_b)

        asyncio.run(exercise())

    def test_jdp_rounded_cam_roundtrip_through_two_desktops(self):
        from functools import partial
        from test_jdp_rounded_cam_roundtrip import exercise_roundtrip

        async def exercise():
            async with self.desktop_bridge() as (jdp, workspace_a, _):
                async with self.desktop_bridge() as (dxf, workspace_b, _):
                    await exercise_roundtrip(self, partial(self.bridge_reply, jdp), workspace_a,
                                             partial(self.bridge_reply, dxf), workspace_b)

        asyncio.run(exercise())

    def test_layered_plate_through_desktop_stdio(self):
        from functools import partial
        from test_ai_2d_roundtrip import exercise_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_plate(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_curved_panel_through_desktop_stdio(self):
        from functools import partial
        from test_curved_part_roundtrip import exercise_curved_panel

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_curved_panel(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_oval_panel_through_desktop_stdio(self):
        from functools import partial
        from test_oval_part_roundtrip import exercise_oval

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_oval(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_block_plate_through_desktop_stdio(self):
        from functools import partial
        from test_block_plate_roundtrip import exercise_block_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_block_plate(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_rotated_block_plate_through_desktop_stdio(self):
        from functools import partial
        from test_rotated_block_plate import exercise_rotated_block_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_rotated_block_plate(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_mixed_scale_plate_through_desktop_stdio(self):
        from functools import partial
        from test_rotated_block_plate import exercise_rotated_block_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_rotated_block_plate(self, partial(self.bridge_reply, client), workspace, scaled=True)

        asyncio.run(exercise())

    def test_jdp_plate_roundtrip_through_desktop_stdio(self):
        from functools import partial
        from test_jdp_plate_roundtrip import exercise_jdp_plate

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_jdp_plate(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_notched_pocket_roundtrip_through_desktop_stdio(self):
        from functools import partial
        from test_notched_pocket_roundtrip import exercise_notched_roundtrip

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_notched_roundtrip(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_corner_pocket_roundtrip_through_desktop_stdio(self):
        from functools import partial
        from test_corner_pocket_roundtrip import exercise_corner_roundtrip

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, _):
                await exercise_corner_roundtrip(self, partial(self.bridge_reply, client), workspace)

        asyncio.run(exercise())

    def test_stdio_trace_uses_desktop_job_and_selected_layers(self):
        async def exercise():
            async with self.trace_bridge() as (client, workspace, initial):
                guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
                settings = {"threshold": 128, "calibration": {
                    "p0_px": [10, 16], "p1_px": [79, 16], "length_mm": 34.5,
                }}
                started = await self.bridge_ok(client, "start_image_trace", path="trace.png", **guard,
                                               settings=settings)
                self.assertEqual(started["status"], "processing")
                job_id = started["job_id"]
                ready = await self.wait_for_trace(client, job_id, "review")
                self.assertEqual(ready["path_count"], 2)
                self.assertEqual(ready["calibration"]["mm_per_px"], 0.5)
                page = await self.bridge_ok(client, "get_image_trace", job_id=job_id, offset=1, limit=1)
                self.assertEqual(page["paths"], ready["paths"][1:])
                self.assertEqual(await self.bridge_ok(client, "get_document"), initial)

                arguments = {"job_id": job_id, "expected_review_revision": ready["review_revision"],
                             "role_overrides": {page["paths"][0]["id"]: "annotation"}, "confirm_issues": True}
                await self.bridge_ok(client, "apply_image_trace", **arguments, **guard)
                applied = (await self.wait_for_trace(client, job_id, "applied"))["applied"]
                document = await self.bridge_ok(client, "get_document")
                self.assertEqual(document["revision"], initial["revision"] + 1)
                self.assertEqual(document["entity_count"], 2)
                selection = await self.bridge_ok(client, "get_selection", document_id=initial["document_id"])
                self.assertEqual([item["id"] for item in selection["entities"]], applied["entity_ids"])
                repeated = await self.bridge_ok(client, "apply_image_trace", **arguments, **guard)
                self.assertEqual(repeated["applied"], applied)
                self.assertEqual(await self.bridge_ok(client, "get_document"), document)

                layer = applied["layer_names"]["body"]
                guard["expected_revision"] = document["revision"]
                exported = await self.bridge_ok(client, "export_dxf", path="body.dxf", layer_names=[layer], **guard)
                self.assertEqual(exported["entity_count"], 1)
                bodies = list(ezdxf.readfile(workspace / "body.dxf").modelspace())
                self.assertEqual([item.dxf.layer for item in bodies], [layer])
                self.assertEqual(bodies[0].dxftype(), "LINE")
                self.assertAlmostEqual((bodies[0].dxf.end - bodies[0].dxf.start).magnitude, 34.5)

        asyncio.run(exercise())

    def test_trace_bridge_rejects_stale_or_outside_workspace_input(self):
        async def exercise():
            async with self.trace_bridge() as (client, _, initial):
                guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
                for tool, path in (("start_image_trace", "../trace.png"), ("export_dxf", "../trace.dxf")):
                    denied = await self.bridge_reply(client, tool, path=path, **guard)
                    self.assertEqual(denied["error"]["code"], "PATH_OUTSIDE_WORKSPACE")
                absent = await self.bridge_reply(client, "get_image_trace", job_id="missing")
                self.assertEqual(absent["error"]["code"], "UNKNOWN_TRACE_JOB")
                started = await self.bridge_ok(client, "start_image_trace", path="trace.png", **guard)
                job_id = started["job_id"]
                ready = await self.wait_for_trace(client, job_id, "review")
                for settings in ({"threshold": "128"}, {"roi": [0, 0, True, 64]}, {"calibration": {
                    "p0_px": [10, 16], "p1_px": [79, 16], "lenght_mm": 34.5,
                }}):
                    invalid = await client.call_tool("start_image_trace", {
                        "path": "trace.png", "settings": settings, **guard,
                    })
                    self.assertTrue(invalid.is_error)
                    self.assertEqual(await self.bridge_ok(client, "get_image_trace", job_id=job_id), ready)
                for arguments in ({"offset": True}, {"limit": 501}, {"offest": 0}):
                    invalid = await client.call_tool("get_image_trace", {"job_id": job_id, **arguments})
                    self.assertTrue(invalid.is_error or
                                    invalid.structured_content["error"]["code"] == "INVALID_ARGUMENT")
                for arguments in ({"confirm_issues": 1}, {"role_overrides": {"candidate": "note"}}):
                    invalid = await client.call_tool("apply_image_trace", {
                        "job_id": job_id, "expected_review_revision": ready["review_revision"], **guard, **arguments,
                    })
                    self.assertTrue(invalid.is_error)
                stale_review = await self.bridge_reply(client, "apply_image_trace", job_id=job_id,
                                                       expected_review_revision=ready["review_revision"] + 1, **guard)
                self.assertEqual(stale_review["error"]["code"], "STALE_TRACE")
                await self.bridge_ok(client, "create_line", start_mm=[0, 0], end_mm=[1, 1], **guard)
                for tool, arguments in (("start_image_trace", {"path": "trace.png"}), ("apply_image_trace", {
                    "job_id": job_id, "expected_review_revision": ready["review_revision"],
                })):
                    stale = await self.bridge_reply(client, tool, **arguments, **guard)
                    self.assertEqual(stale["error"]["code"], "STALE_DOCUMENT")
                self.assertEqual((await self.bridge_ok(client, "get_image_trace", job_id=job_id))["status"], "stale")

        asyncio.run(exercise())

    def test_trace_local_commands_without_desktop_session_report_error(self):
        commands = Commands()
        with self.assertRaises(WorkbenchError) as failure:
            commands.call_local("get_image_trace", {"job_id": "missing"}, Path.cwd())
        self.assertEqual(failure.exception.code, "TRACE_UNAVAILABLE")

    def test_a201_readonly_precision_stdio(self):
        async def exercise():
            async with self.desktop_bridge() as (client, _workspace, initial):
                created = await self.bridge_ok(client, "create_circle", center_mm=[-1, 2], radius_mm=4,
                                               document_id=initial["document_id"], expected_revision=initial["revision"])
                target = {"entity_id": created["entity_id"], "document_id": created["document_id"]}
                plain = await self.bridge_ok(client, "get_entity", **target)
                self.assertNotIn("geometry_review", plain)
                current = await self.bridge_ok(client, "get_document")
                report = await self.bridge_ok(client, "get_entity", **target, expected_revision=current["revision"],
                                              review_precision=True)
                self.assertEqual(report["geometry_review"]["length_unit"], "mm")
                self.assertEqual(report["geometry_review"]["status"], "no_issue_detected")
                self.assertEqual(report["entity_id"], created["entity_id"])
                old = await self.bridge_reply(client, "get_entity", **target, expected_revision=initial["revision"],
                                              review_precision=True)
                self.assertEqual(old["error"]["code"], "STALE_DOCUMENT")
                self.assertEqual(current, await self.bridge_ok(client, "get_document"))
        asyncio.run(exercise())

    def test_a118_ordinary_stdio_smoke(self):
        # Independently exercise a real managed desktop window + stdio with
        # one public synthetic ordinary circle and shared undo/redo. No native
        # machining/sample fixtures; keep this separately selectable.
        from test_a1_workflow import ordinary_smoke
        asyncio.run(ordinary_smoke(self))

    def test_real_stdio_and_desktop_share_the_same_document(self):
        asyncio.run(self.exercise_bridge())

    def test_native_jdp_migrates_through_the_desktop_bridge(self):
        require_local_fixtures(self, NATIVE_BAMBOO_JDP)

        async def exercise():
            async with self.desktop_bridge() as (client, workspace, initial):
                source = workspace / "旧竹图.jdp"
                shutil.copyfile(NATIVE_BAMBOO_JDP, source)
                dirty = await self.bridge_ok(client, "create_circle", center_mm=[0, 0], radius_mm=5,
                                             document_id=initial["document_id"], expected_revision=initial["revision"])
                guard = {"document_id": dirty["document_id"], "expected_revision": dirty["revision"]}
                unsaved = await self.bridge_reply(client, "import_jdp", path=source.name, **guard)
                self.assertEqual(unsaved["error"]["code"], "UNSAVED_CHANGES")
                await self.bridge_ok(client, "save_project_as", path="轮廓.cad.json", **guard)
                migrated = await self.bridge_ok(client, "import_jdp", path=source.name, **guard)
                self.assertEqual(migrated["entity_count"], 719)
                self.assertNotEqual(migrated["document_id"], dirty["document_id"])
                bounds = await self.bridge_ok(client, "measure_bounds", document_id=migrated["document_id"])
                self.assertAlmostEqual(bounds["bounds"]["width"], 279.436271, places=4)

        asyncio.run(exercise())

    async def exercise_bridge(self):
        source, count = bamboo_or_sample_dxf(self)
        width = 279.436271 if source == BAMBOO_DXF else 20
        with tempfile.TemporaryDirectory(prefix="engraving-") as folder:
            workspace = Path(folder)
            imported = workspace / "测试输入.dxf"
            shutil.copyfile(source, imported)
            parameters = StdioServerParameters(
                command=sys.executable,
                args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", folder],
                cwd=folder, env={"PYTHONPATH": BRIDGE_SOURCE},
            )
            async with Client(parameters, mode="legacy", read_timeout_seconds=30) as client:
                async def request(tool_name, /, **arguments):
                    reply = await client.call_tool(tool_name, arguments)
                    self.assertIsNotNone(reply.structured_content)
                    return reply.structured_content

                async def ok(tool_name, /, **arguments):
                    reply = await request(tool_name, **arguments)
                    self.assertTrue(reply["ok"], reply)
                    return reply["result"]

                tools = await client.list_tools()
                self.assertEqual({tool.name for tool in tools.tools}, PUBLIC_TOOLS)
                self.assertEqual((await request("get_document"))["error"]["code"], "APP_OFFLINE")
                process = subprocess.Popen(
                    [sys.executable, "-B", "-X", "utf8", "-m", "engraving.desktop", "--workspace", folder],
                    cwd=folder, env={**os.environ, "PYTHONPATH": BRIDGE_SOURCE, "QT_QPA_PLATFORM": "offscreen"},
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                )
                try:
                    for _ in range(40):
                        current = await request("get_document")
                        if current["ok"]:
                            break
                        if process.poll() is not None:
                            self.fail(process.stderr.read().decode("utf-8", errors="replace"))
                        await asyncio.sleep(0.15)
                    self.assertTrue(current["ok"], current)
                    initial = current["result"]

                    def guard(document):
                        return {"document_id": document["document_id"],
                                "expected_revision": document["revision"]}

                    vertices = [[0, 0], [2, 0, 0.325], [1, 1, -0.075], [0, 0, 1.23e290]]
                    preview = await ok("create_polyline", vertices_mm=vertices, preview=True, **guard(initial))
                    self.assertEqual(preview["preview"][0]["vertices"][1:], vertices[1:])
                    self.assertEqual(await ok("get_document"), initial)
                    constrained = await ok("construct_line", spec={"mode": "angle", "start_mm": [1, 2],
                        "angle_deg": 90, "length_mm": 10}, preview=True, **guard(initial))
                    self.assertEqual(constrained["preview"][0]["end"], [1, 12])
                    path = await ok("create_polyline_from_segments", start_mm=[0, 0],
                        segments=[{"mode": "line", "end_mm": [5, 0]},
                                  {"mode": "chord_sweep", "end_mm": [10, 5], "sweep_deg": 90}],
                        preview=True, **guard(initial))
                    self.assertEqual(path["preview"][0]["vertices"][-1], [10, 5, 0])
                    arc = await ok("construct_arc", spec={"mode": "center_length", "center_mm": [0, 0],
                        "radius_mm": 2, "length_mm": 3.141592653589793, "start_mm": [2, 0],
                        "direction_point_mm": [0, 2]}, preview=True, **guard(initial))
                    self.assertAlmostEqual(arc["preview"][0]["end_angle"], 90)
                    spline = await ok("create_spline", points_mm=[[0, 0], [5, 3], [10, 0]],
                        start_tangent_mm=[1, 0], end_tangent_mm=[1, 0], preview=True, **guard(initial))
                    self.assertIn([5, 3, 0], [[round(x, 8) for x in vertex]
                                             for vertex in spline["preview"][0]["vertices"]])
                    rails = await ok("create_double_line", points_mm=[[0, 0], [10, 0]],
                        width_mm=4.0, preview=True, **guard(initial))
                    self.assertEqual({item["vertices"][0][1] for item in rails["preview"]}, {2, -2})
                    self.assertEqual(await ok("get_document"), initial)

                    self.assertEqual((await request("import_dxf", path=str(source),
                                                    source_unit="mm", **guard(initial)))["error"]["code"],
                                     "PATH_OUTSIDE_WORKSPACE")
                    drawing = await ok("import_dxf", path=imported.name, source_unit="mm", **guard(initial))
                    self.assertEqual(drawing["entity_count"], count)
                    limits = await ok("measure_bounds", document_id=drawing["document_id"])
                    self.assertAlmostEqual(limits["bounds"]["width"], width, places=5)
                    circle = await ok("create_circle", center_mm=[0, 0], radius_mm=5, **guard(drawing))
                    selected = await ok("get_selection", document_id=drawing["document_id"])
                    self.assertEqual(selected["entities"], [{"id": circle["entity_id"], "type": "CIRCLE"}])
                    chosen = await ok("get_entity", document_id=drawing["document_id"],
                                      entity_id=circle["entity_id"])
                    self.assertEqual(chosen["radius"], 5)
                    self.assertEqual((await request("undo", **guard(drawing)))["error"]["code"],
                                     "STALE_DOCUMENT")
                    state = await ok("get_document")
                    self.assertEqual(state["entity_count"], count + 1)
                    undone = await ok("undo", **guard(state))
                    self.assertEqual(undone["entity_count"], count)
                    redone = await ok("redo", **guard(undone))
                    self.assertEqual(redone["entity_count"], count + 1)
                    await ok("save_project_as", path="测试.cad.json", **guard(redone))
                    reopened = await ok("open_project", path="测试.cad.json", **guard(redone))
                    self.assertNotEqual(reopened["document_id"], drawing["document_id"])
                    file = await ok("export_dxf", path="导出.dxf", **guard(reopened))
                    self.assertEqual(file["entity_count"], count + 1)
                    self.assertTrue((workspace / "导出.dxf").is_file())

                    copied = await ok("copy_entities", entity_ids=[circle["entity_id"]],
                                      delta_mm=[3, 4], **guard(reopened))
                    ids = copied["entity_ids"]
                    self.assertEqual(copied["entity_count"], count + 2)
                    self.assertNotEqual(ids, [circle["entity_id"]])
                    rotated = await ok("rotate_entities", entity_ids=ids, pivot_mm=[0, 0],
                                       angle_deg=90, **guard(copied))
                    mirrored = await ok("mirror_entities", entity_ids=ids, axis_start_mm=[0, 0],
                                        axis_end_mm=[1, 0], **guard(rotated))
                    scaled = await ok("scale_entities", entity_ids=ids, pivot_mm=[0, 0],
                                      factor=2, **guard(mirrored))
                    self.assertEqual(scaled["entity_ids"], ids)
                    shape = await ok("get_entity", entity_id=ids[0], document_id=scaled["document_id"])
                    self.assertAlmostEqual(shape["center"][0], -8)
                    self.assertAlmostEqual(shape["center"][1], -6)
                    self.assertEqual(shape["radius"], 10)

                    for name, arguments in (
                        ("copy_entities", {"delta_mm": [True, "0"]}),
                        ("copy_entities", {"delta_mm": [15, 0], "expected_revision": True}),
                        ("rotate_entities", {"pivot_mm": [0, 0], "angle_deg": True, "keep_original": "yes"}),
                        ("mirror_entities", {"axis_start_mm": [0, 0], "axis_end_mm": [1, 0], "keep_orignal": True}),
                        ("scale_entities", {"pivot_mm": [0, 0], "factor": "2"}),
                    ):
                        with self.subTest(tool=name, arguments=arguments):
                            reply = await client.call_tool(name, {"entity_ids": ids, **guard(scaled), **arguments})
                            error = reply.structured_content or {}
                            self.assertTrue(reply.is_error or error.get("error", {}).get("code") == "INVALID_ARGUMENT")
                            self.assertEqual(await ok("get_document"), {key: value for key, value in scaled.items()
                                                                         if key != "entity_ids"})

                    snapped = await ok("snap_point", document_id=scaled["document_id"],
                                       point_mm=shape["center"], tolerance_mm=0.01, kinds=["center"])
                    self.assertEqual(snapped["hit"]["entity_id"], ids[0])
                    self.assertEqual(snapped["revision"], scaled["revision"])
                    self.assertIsNone((await ok("snap_point", document_id=scaled["document_id"],
                                                point_mm=[1e6, 1e6], tolerance_mm=1))["hit"])
                    aligned = await ok("align_entities", entity_ids=[circle["entity_id"], *ids],
                                       reference_id=circle["entity_id"], mode="bottom", **guard(scaled))
                    self.assertEqual(aligned["entity_ids"], ids)
                    self.assertAlmostEqual((await ok("get_entity", document_id=aligned["document_id"],
                                                     entity_id=ids[0]))["center"][1], 5)
                    array = await ok("array_rectangular", entity_ids=ids, rows=2, columns=2,
                                     step_x_mm=32, step_y_mm=25, **guard(aligned))
                    self.assertEqual((array["entity_count"], len(array["entity_ids"])), (count + 5, 3))
                    for rows in (0, True, "2"):
                        invalid = await client.call_tool("array_rectangular", {
                            "entity_ids": ids, "rows": rows, "columns": 2, "step_x_mm": 32,
                            "step_y_mm": 25, **guard(array),
                        })
                        self.assertTrue(invalid.is_error or
                                        invalid.structured_content["error"]["code"] == "INVALID_ARGUMENT")
                    stale = await request("array_rectangular", entity_ids=ids, rows=2, columns=2,
                                          step_x_mm=32, step_y_mm=25, **guard(aligned))
                    self.assertEqual(stale["error"]["code"], "STALE_DOCUMENT")
                    unarrayed = await ok("undo", **guard(array))
                    self.assertEqual(unarrayed["entity_count"], count + 2)

                    layer = await ok("create_layer", name="轮廓", color=2, **guard(unarrayed))
                    first_edge = await ok("create_line", start_mm=[0, 0], end_mm=[10, 0], layer="轮廓", **guard(layer))
                    second_edge = await ok("create_line", start_mm=[10, 0], end_mm=[10, 10], layer="轮廓",
                                           **guard(first_edge))
                    join_ids = [first_edge["entity_id"], second_edge["entity_id"]]
                    preview = await ok("join_contours", entity_ids=join_ids, preview=True, **guard(second_edge))
                    self.assertEqual(preview["revision"], second_edge["revision"])
                    self.assertEqual(preview["preview"][0]["type"], "POLYLINE")
                    joined = await ok("join_contours", entity_ids=join_ids, **guard(second_edge))
                    self.assertEqual(joined["removed_entity_ids"], join_ids[1:])
                    measurement = await ok("measure_geometry", document_id=joined["document_id"],
                                           entity_ids=joined["entity_ids"])
                    self.assertEqual(measurement["length_mm"], 20)
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.communicate(timeout=10)

