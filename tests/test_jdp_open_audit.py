"""Prove source binding is stronger than v1 structure and SHA checking."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp_open_audit import _read_dxf, verify_open_chain_source_audit
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_dxf_open_chain import dxf_rows
from test_jdp_open_cam_roundtrip import DEPTHS, DXF_LAYER, JDP_LAYER, ORIGIN
from test_on_line_arc_readback import _arc, _length, _make_genuine, _ok


TOOL = "verify_open_chain_source_audit"
MISMATCH = "OPEN_CHAIN_SOURCE_MISMATCH"
VERIFY = "cam_verify_audit_json"


def _write_dxf(path, *, z=0, extra=False, **options):
    doc = ezdxf.new("R12")
    doc.layers.new(DXF_LAYER)
    model = doc.modelspace()
    poly = model.add_polyline2d(dxf_rows(**options), format="xyb", dxfattribs={"layer": DXF_LAYER})
    if z:
        point = poly.vertices[0].dxf.location
        poly.vertices[0].dxf.location = (point.x, point.y, z)
    if extra:
        model.add_line((1, 1), (2, 2), dxfattribs={"layer": DXF_LAYER})
    doc.saveas(path)


def _with_file(root, fields, kind, file):
    return fields | {kind + "_path": file, f"expected_{kind}_sha256": sha256((root / file).read_bytes()).hexdigest()}


async def _fixtures(test, req, root):
    path, raw = await _make_genuine(test, req, root, "source-ccw")
    reverse, _ = await _make_genuine(test, req, root, "source-cw", backward=True)
    _write_dxf(root / "source-backward.dxf", reverse=True)
    fields = {"jdp_layer": JDP_LAYER, "dxf_layer": DXF_LAYER}
    for key, name in (("jdp", "source-ccw.jdp"), ("dxf", "source-backward.dxf"), ("audit", path.name)):
        fields = _with_file(root, fields, key, name)
    return fields, raw, reverse.name


async def exercise_open_source_binding(test, req, root):
    args, raw, reverse = await _fixtures(test, req, root)
    before = await _ok(test, req, "get_document")

    async def reject(code, overrides, *, mention=""):
        reply = await req(TOOL, **(args | overrides))
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertIn(mention, reply["error"]["message"])
        test.assertNotIn("result", reply)

    variants = (
        (args, True),
        (_with_file(root, _with_file(root, args, "audit", reverse), "jdp", "source-cw.jdp"), False),
    )
    for fields, dxf_reversed in variants:
        checked = await _ok(test, req, TOOL, **fields)
        test.assertEqual((checked["scope"], checked["geometry_matches"], checked["sha256_matches"]),
                         ("offline_open_chain_source_audit_only", True, True))
        test.assertEqual(checked["sha256"],
                         {key: fields[f"expected_{field}_sha256"] for key, field in
                          (("jdp", "jdp"), ("r12_dxf", "dxf"), ("audit", "audit"))})
        test.assertEqual((checked["dxf_reversed"], checked["direction"]), (dxf_reversed, "jdp_record_order"))
        test.assertEqual((checked["work_origin_mm"], checked["depths_mm"], checked["cutting_segments"],
                          checked["audit_row_count"]), (ORIGIN, DEPTHS, 9, 17))
        test.assertEqual((checked["source_identity"], checked["machine_acceptance"]),
                         ("not_verified", "not_assessed"))
        for result in checked["geometry_by_source"].values():
            test.assertLess(result["max_bound_mm"], 1e-5)
            test.assertLess(result["max_sweep_delta_deg"], 2e-5)

    ref = json.loads(raw)
    alternative = deepcopy(ref)
    for i in range(3):
        path, arc = _arc(alternative, i)
        arc["sweep_deg"] -= 360
        path["cut_length_mm"] = _length(path)

    shift = deepcopy(ref)
    for level in shift["levels"]:
        for row in level["paths"][0]["rows"]:
            for key in ("start_mm", "end_mm", "center_mm"):
                if key in row:
                    row[key][0] += 0.25

    misplaced_origin = deepcopy(ref)
    misplaced_origin["work_origin_mm"][0] += 0.25

    extra = deepcopy(ref)
    for level in extra["levels"]:
        path, = level["paths"]
        rows = path["rows"]
        i = next(i for i, row in enumerate(rows) if row["motion"] == "cut")
        a, b = rows[i]["start_mm"], rows[i]["end_mm"]
        midpoint = [(x + y) / 2 for x, y in zip(a, b)]
        rows[i:i + 1] = [rows[i] | {"end_mm": midpoint}, rows[i] | {"start_mm": midpoint}]
        for j, row in enumerate(rows):
            row["row_index"] = j
        path["total_rows"] += 1
        path["cut_length_mm"] = _length(path)
        extra["row_count"] += 1

    for name, report, message in (("complement", alternative, "第 2 段"),
                                  ("translated", shift, "第 1 段"),
                                  ("other-origin", misplaced_origin, "第 1 段"),
                                  ("extra-cut", extra, "切削必须恰好")):
        file = name + ".cam-audit.json"
        (root / file).write_text(json.dumps(report), encoding="utf-8")
        changed = _with_file(root, args, "audit", file)
        genuine_sha = changed["expected_audit_sha256"]
        test.assertTrue((await _ok(test, req, VERIFY, path=file, expected_sha256=genuine_sha))["sha256_matches"])
        await reject(MISMATCH, changed, mention=message)
    await reject(MISMATCH, _with_file(root, args, "audit", reverse), mention="第 1 段")

    for name, options, code, mention in (
        ("shift-source", dict(shift=0.25), MISMATCH, "第 1 段"),
        ("long-source", dict(sweep=-340, reverse=True), MISMATCH, "第 2 段"),
        ("not-planar", dict(z=0.001), "COMPARE_OPEN_CHAIN", "非平面"),
        ("two-objects", dict(extra=True), "COMPARE_ENTITY_COUNT", "一个实体"),
    ):
        file = name + ".dxf"
        _write_dxf(root / file, **options)
        await reject(code, _with_file(root, args, "dxf", file), mention=mention)

    for field in ("jdp", "dxf", "audit"):
        await reject("PATH_OUTSIDE_WORKSPACE", {field + "_path": "../" + args[field + "_path"]})
        await reject("AUDIT_REPORT_SHA_MISMATCH" if field == "audit" else "REFERENCE_SHA_MISMATCH",
                     {f"expected_{field}_sha256": "0" * 64})
    await reject("COMPARE_ENTITY_COUNT", dict(dxf_layer="wrong"))
    await reject("COMPARE_ENTITY_COUNT", dict(jdp_layer="wrong"))

    recorded = {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}
    await _ok(test, req, TOOL, **args)
    test.assertEqual(await _ok(test, req, "get_document"), before)
    test.assertEqual({f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}, recorded)


class JdpOpenSourceAuditTests(unittest.TestCase):
    def test_binds_exact_directed_sources_without_writing(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            command, server = Commands(), make_server(root)

            def local(ws, name, params):
                try:
                    return {"ok": True, "result": command.call_local(name, params, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **params):
                return (await server.call_tool(name, params)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_open_source_binding(self, request, root))

    def test_same_bytes_are_parsed_and_path_change_invalidates_result(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands = Commands()

            async def request(name, **params):
                return {"ok": True, "result": commands.call_local(name, params, root)}

            args, _, _ = asyncio.run(_fixtures(self, request, root))
            dxf = root / args["dxf_path"]
            original = dxf.read_bytes()

            def change_before_parse(path, layer, unit, *, snapshot):
                self.assertEqual(snapshot, original)
                dxf.write_bytes(b"changed on disk, not the supplied bytes")
                return _read_dxf(path, layer, unit, snapshot=snapshot)

            with patch("engraving.jdp_open_audit._read_dxf", side_effect=change_before_parse):
                with self.assertRaises(WorkbenchError) as caught:
                    verify_open_chain_source_audit(root, **args)
            self.assertEqual(caught.exception.code, "REFERENCE_FILE_CHANGED")

    def test_lowercase_file_digests_and_uncertain_precision_fail_closed(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands = Commands()

            async def request(name, **params):
                return {"ok": True, "result": commands.call_local(name, params, root)}

            args, raw, _ = asyncio.run(_fixtures(self, request, root))
            for name in ("jdp", "dxf", "audit"):
                for bad in ("A" * 64, None, "abc", 123):
                    with self.subTest(name=name, bad=bad), self.assertRaises(WorkbenchError) as invalid:
                        verify_open_chain_source_audit(root, **(args | {f"expected_{name}_sha256": bad}))
                    self.assertEqual(invalid.exception.code, "INVALID_ARGUMENT")
            report = json.loads(raw)
            report["work_origin_mm"][0] = 2**46
            name = "coarse-origin.cam-audit.json"
            (root / name).write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaises(WorkbenchError) as mismatch:
                verify_open_chain_source_audit(root, **_with_file(root, args, "audit", name))
            self.assertEqual(mismatch.exception.code, MISMATCH)
            self.assertIn("数值精度", str(mismatch.exception))
