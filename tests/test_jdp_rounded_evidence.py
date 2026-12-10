"""Only synthetic bytes; no licensed JDPaint or controller is required."""

import asyncio
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp_rounded_evidence import FORMAT, MAX_SOURCE_BYTES, inspect_rounded_reference_evidence
from engraving.jdp_dxf_rectangle import compare_jdp_dxf_rounded_rectangle
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_dxf_rectangle import dxf_rows
from test_jdp_rounded_cam_roundtrip import DXF, JDP, LAYER, SHIFTED, write_fixtures

TOOL = "inspect_rounded_reference_evidence"
MANIFEST = "rounded-reference.json"


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def write_manifest(root, *, dxf=DXF, source=None):
    data = {
        "format": FORMAT,
        "schema_version": 1,
        "units": "mm",
        "tolerance_mm": 0.00001,
        "source": source or {"type": "synthetic"},
        "jdp": {"path": JDP, "sha256": digest(root / JDP), "layer": LAYER},
        "r12_dxf": {"path": dxf, "sha256": digest(root / dxf), "layer": LAYER},
    }
    write_data(root, data)
    return data


def write_data(root, data):
    (root / MANIFEST).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


async def exercise_evidence(test, request, root):
    write_fixtures(root)

    async def ok(name=TOOL, **args):
        reply = await request(name, **(args or ({"path": MANIFEST} if name == TOOL else {})))
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def fails(code, **args):
        reply = await request(TOOL, **(args or {"path": MANIFEST}))
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code)
        test.assertNotIn("result", reply)

    state = await ok("get_document")
    saved = write_manifest(root)
    props = await ok()
    test.assertEqual((props["source_declaration"], props["source_identity"], props["machine_acceptance"]),
                     ({"type": "synthetic"}, "not_verified", "not_assessed"))
    test.assertEqual(props["manifest_sha256"], digest(root / MANIFEST))
    test.assertTrue(all(row["sha256_matches_manifest"] for row in props["sources"].values()))
    test.assertEqual(props["sources"]["r12_dxf"]["sha256"], saved["r12_dxf"]["sha256"])
    check = props["geometry_comparison"]
    test.assertTrue(check["within_tolerance"])
    test.assertEqual((check["dxf_bounds_mm"]["width"], check["dxf_bounds_mm"]["height"]), (100, 60))
    test.assertEqual([row["kind"] for row in check["segments"]].count("arc"), 4)
    test.assertTrue(all(abs(row["dxf"]["radius_mm"] - 5) <= 1e-8
                        for row in check["segments"] if row["kind"] == "arc"))

    source = {"type": "declared_jdpaint", "build": "5.21.3.1029"}
    write_manifest(root, source=source)
    claim_only = await ok()
    test.assertEqual(claim_only["source_declaration"], source)
    test.assertEqual(claim_only["source_identity"], "not_verified")
    test.assertEqual(claim_only["machine_acceptance"], "not_assessed")
    test.assertEqual(claim_only["geometry_comparison"], check)
    write_manifest(root, source=source | {"verified": True})
    await fails("INVALID_REFERENCE_MANIFEST")

    initial = (root / DXF).read_bytes()
    write_data(root, saved)
    (root / DXF).write_bytes(initial + b"\n")
    await fails("REFERENCE_SHA_MISMATCH")
    write_manifest(root)
    test.assertEqual((await ok())["geometry_comparison"], check)
    (root / DXF).write_bytes(initial)
    write_manifest(root, dxf=SHIFTED)
    moved = await ok()
    test.assertTrue(moved["sources"]["r12_dxf"]["sha256_matches_manifest"])
    test.assertAlmostEqual(moved["geometry_comparison"]["deviation_bound_mm"], .25, places=5)
    test.assertFalse(moved["geometry_comparison"]["within_tolerance"])

    for fields, code in (
        ({"units": "inch"}, "INVALID_REFERENCE_MANIFEST"),
        ({"schema_version": True}, "INVALID_REFERENCE_MANIFEST"),
        ({"tolerance_mm": 4}, "INVALID_REFERENCE_MANIFEST"),
        ({"machine_ready": True}, "INVALID_REFERENCE_MANIFEST"),
        ({"jdp": saved["jdp"] | {"layer": LAYER.lower()}}, "COMPARE_ENTITY_COUNT"),
        ({"jdp": saved["jdp"] | {"path": "../outside.jdp"}}, "PATH_OUTSIDE_WORKSPACE"),
        ({"r12_dxf": saved["r12_dxf"] | {"path": "X:relative.dxf"}}, "PATH_OUTSIDE_WORKSPACE"),
    ):
        write_data(root, saved | fields)
        await fails(code)
    write_data(root, {key: value for key, value in saved.items() if key != "units"})
    await fails("INVALID_REFERENCE_MANIFEST")
    (root / MANIFEST).write_text(json.dumps(saved).replace('"layer":', '"layer":"", "layer":', 1),
                                encoding="utf-8")
    await fails("INVALID_REFERENCE_MANIFEST")
    write_data(root, saved)
    await fails("PATH_OUTSIDE_WORKSPACE", path="../outside.json")
    before = {name: (root / name).read_bytes() for name in (JDP, DXF, SHIFTED, MANIFEST)}
    listing = {p.name for p in root.iterdir()}
    await ok()
    test.assertEqual(await ok("get_document"), state)
    test.assertEqual({name: (root / name).read_bytes() for name in before}, before)
    test.assertEqual({p.name for p in root.iterdir()}, listing)


class JdpRoundedEvidenceTests(unittest.TestCase):
    def test_strict_mcp_preflight_and_declared_source(self):
        with TemporaryDirectory() as temp:
            ws = Path(temp).resolve()
            commands = Commands()
            server = make_server(ws)

            def dispatch(root, tool, fields):
                try:
                    return {"ok": True, "result": commands.call_local(tool, fields, root)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **fields):
                return (await server.call_tool(name, fields)).structured_content

            async def run():
                tool, = [t for t in await server.list_tools() if t.name == TOOL]
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertEqual(tool.input_schema["required"], ["path"])
                self.assertEqual(set(tool.input_schema["properties"]), {"path"})
                with self.assertRaises(ToolError):
                    await request(TOOL, path=MANIFEST, workspace="C:/")
                await exercise_evidence(self, request, ws)

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(run())

    def test_windows_path_and_handle_ctime_may_differ_without_file_change(self):
        # Model CPython 3.12 on Windows, including a descriptor-only change
        # with identical size, mtime, path, and bytes. This also runs on Linux.
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write_fixtures(root)
            write_manifest(root)
            paths = {root / name for name in (MANIFEST, JDP, DXF)}
            sources = {((st := p.stat()).st_dev, st.st_ino) for p in paths}
            old_stat, old_fstat = Path.stat, os.fstat
            change_handle_only = False

            def times(info, ctime):
                keys = ("st_mode", "st_ino", "st_dev", "st_size", "st_mtime_ns")
                return SimpleNamespace(**{key: getattr(info, key) for key in keys},
                                       st_birthtime_ns=70, st_ctime_ns=ctime)

            def path_stat(path, *args, **kwargs):
                info = old_stat(path, *args, **kwargs)
                return times(info, 70) if path in paths else info

            def handle_stat(fd):
                info = old_fstat(fd)
                if (info.st_dev, info.st_ino) in sources:
                    return times(info, 90 if not change_handle_only else 91)
                return info

            def compare_then_mutate(*args, **kwargs):
                nonlocal change_handle_only
                result = compare_jdp_dxf_rounded_rectangle(*args, **kwargs)
                change_handle_only = True
                return result

            with (patch("engraving.jdp_rounded_evidence._WINDOWS", True),
                  patch.object(Path, "stat", path_stat),
                  patch("engraving.jdp_rounded_evidence.os.fstat", side_effect=handle_stat)):
                report = inspect_rounded_reference_evidence(root, MANIFEST)
                self.assertTrue(report["geometry_comparison"]["within_tolerance"])
                with patch("engraving.jdp_rounded_evidence.compare_jdp_dxf_rounded_rectangle",
                           side_effect=compare_then_mutate):
                    self.assert_error(root, "REFERENCE_FILE_CHANGED")
                self.assertTrue(change_handle_only)

    def test_hashed_snapshot_bound_to_parser_and_changed_file_fails(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fixtures(root)
            write_manifest(root)
            calls = []

            def change_then_compare(jdp, dxf, **args):
                expected = (root / DXF).read_bytes()
                self.assertEqual(args["dxf_snapshot"], expected)
                (root / DXF).write_bytes((root / SHIFTED).read_bytes())
                (root / DXF).touch()
                result = compare_jdp_dxf_rounded_rectangle(jdp, dxf, **args)
                calls.append(result["within_tolerance"])
                return result

            with patch("engraving.jdp_rounded_evidence.compare_jdp_dxf_rounded_rectangle",
                       side_effect=change_then_compare):
                self.assert_error(root, "REFERENCE_FILE_CHANGED")
            self.assertEqual(calls, [True])

    def test_bounds_versions_and_geometry_scope_are_fail_closed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fixtures(root)
            initial = write_manifest(root)
            for raw in (b"\xff", b"{}", b" " * 8193):
                (root / MANIFEST).write_bytes(raw)
                self.assert_error(root, "INVALID_FILE" if len(raw) > 8192 else "INVALID_REFERENCE_MANIFEST")
            (root / MANIFEST).write_text(json.dumps(initial).replace("1e-05", "NaN"), encoding="utf-8")
            self.assert_error(root, "INVALID_REFERENCE_MANIFEST")
            write_data(root, initial | {"schema_version": 2})
            self.assert_error(root, "INVALID_REFERENCE_MANIFEST")
            write_data(root, initial)
            with (root / DXF).open("r+b") as stream:
                stream.truncate(MAX_SOURCE_BYTES + 1)
            self.assert_error(root, "INVALID_FILE")

            document = ezdxf.new("R12")
            document.layers.new(LAYER)
            document.modelspace().add_polyline2d(dxf_rows(r=6), format="xyb", close=True,
                                                 dxfattribs={"layer": LAYER})
            document.saveas(root / DXF)
            write_manifest(root)
            self.assert_error(root, "REFERENCE_PROFILE_OUT_OF_SCOPE")
            (root / DXF).write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00")
            write_manifest(root)
            self.assert_error(root, "INVALID_FILE")

    def test_symlink_to_evidence_outside_workspace_is_refused(self):
        with TemporaryDirectory() as tmp, TemporaryDirectory() as outside:
            root = Path(tmp)
            write_fixtures(root)
            write_manifest(root)
            (root / DXF).replace(Path(outside) / DXF)
            try:
                (root / DXF).symlink_to(Path(outside) / DXF)
            except (OSError, NotImplementedError):
                self.skipTest("current platform does not allow creating file symlinks")
            self.assert_error(root, "PATH_OUTSIDE_WORKSPACE")

    def assert_error(self, root, code):
        with self.assertRaises(WorkbenchError) as failure:
            inspect_rounded_reference_evidence(root, MANIFEST)
        self.assertEqual(failure.exception.code, code)
