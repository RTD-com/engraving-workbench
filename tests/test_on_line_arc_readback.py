"""Existing CAM report reader must reject internally inconsistent true arcs."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from math import dist, fsum, radians
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_curved_part_roundtrip import guard
from test_jdp_dxf_open_chain import composite
from test_jdp_open_cam_roundtrip import JDP_LAYER, SPEC
from test_jdp_preflight import drawing

VERIFY = "cam_verify_audit_json"


def _arc(report, level):
    path, = report["levels"][level]["paths"]
    row, = (r for r in path["rows"] if r["geometry"] == "arc")
    return path, row


def _length(path):
    return fsum(r["radius_mm"] * radians(abs(r["sweep_deg"])) if r["geometry"] == "arc"
                else dist(r["start_mm"], r["end_mm"]) for r in path["rows"] if r["motion"] == "cut")


def _alter(report, level, mutator, *, update_length=False):
    changed = deepcopy(report)
    path, row = _arc(changed, level)
    mutator(row)
    if update_length:
        path["cut_length_mm"] = _length(path)
    return changed, f"levels[{level}].paths[0].rows[{row['row_index']}]"


async def _ok(test, request, tool, **kwargs):
    result = await request(tool, **kwargs)
    test.assertTrue(result["ok"], result)
    return result["result"]


async def _make_genuine(test, request, root, name, *, backward=False, circle=False):
    initial = await _ok(test, request, "get_document")
    if circle:
        entity = await _ok(test, request, "create_circle", center_mm=[-20, -15], radius_mm=4,
                           **guard(initial))
        entity_id = entity["entity_id"]
        before = await _ok(test, request, "get_document")
    else:
        path = root / (name + ".jdp")
        source, _ = drawing([(JDP_LAYER, [composite(reverse=backward)])])
        path.write_bytes(source)
        before = await _ok(test, request, "import_jdp", path=path.name, source_unit="mm", **guard(initial))
        one, = (await _ok(test, request, "list_entities", layer=JDP_LAYER, **guard(before)))["entities"]
        entity_id = one["id"]
    args = dict(entity_ids=[entity_id], spec=SPEC, **guard(before))
    preview = await _ok(test, request, "cam_preview", **args)
    output = root / (name + ".cam-audit.json")
    receipt = await _ok(test, request, "cam_export_audit_json", output_path=output.name,
                        plan_hash=preview["plan_hash"], **args)
    payload = output.read_bytes()
    test.assertEqual(sha256(payload).hexdigest(), receipt["sha256"])
    return output, payload


async def exercise_on_line_arc_readback(test, req, root):
    files = [await _make_genuine(test, req, root, "arc-ccw"),
             await _make_genuine(test, req, root, "arc-cw", backward=True),
             await _make_genuine(test, req, root, "circle", circle=True)]
    forward = json.loads(files[0][1])
    test.assertEqual([r["geometry"] for r in forward["levels"][0]["paths"][0]["rows"]],
                     ["line", "line", "arc", "line", "line"])
    for sample, direction in ((forward, 20), (json.loads(files[1][1]), -20)):
        for i in range(3):
            _, row = _arc(sample, i)
            test.assertAlmostEqual(row["sweep_deg"], direction, places=5)
    circular = json.loads(files[2][1])
    test.assertEqual([row["sweep_deg"] for row in circular["levels"][0]["paths"][0]["rows"]
                      if row["geometry"] == "arc"], [180, 180])
    before = await _ok(test, req, "get_document")
    recorded = {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}

    for path, data in files:
        checked = await _ok(test, req, VERIFY, path=path.name, expected_sha256=sha256(data).hexdigest())
        test.assertEqual((checked["mode"], checked["schema_version"], checked["sha256_matches"]),
                         ("on_line", 1, True))
    test.assertFalse((await _ok(test, req, VERIFY, path=files[0][0].name,
                                expected_sha256="0"*64))["sha256_matches"])

    negatives = (
        ("center", 0, lambda r: r["center_mm"].__setitem__(0, r["center_mm"][0] + 0.25), False, "半径"),
        ("sign", 0, lambda r: r.update(sweep_deg=-r["sweep_deg"]), False, "带符号扫角"),
        ("supplement", 1, lambda r: r.update(sweep_deg=r["sweep_deg"] - 360), True, "第一层"),
        ("radius", 0, lambda r: r.update(radius_mm=2*r["radius_mm"], sweep_deg=r["sweep_deg"]/2), False, "半径"),
        ("precision", 0, lambda r: r["center_mm"].__setitem__(0, 2.0**45), False, "精度"),
        ("degenerate", 0, lambda r: r.update(sweep_deg=1e-12), True, "分辨"),
        ("nonfinite", 0, lambda r: r.update(radius_mm=float("inf")), False, "UTF-8 JSON"),
    )
    for name, level, mutate, length, message in negatives:
        with test.subTest(name=name):
            edited, location = _alter(forward, level, mutate, update_length=length)
            raw = json.dumps(edited).encode("utf-8")
            target = root / (name + ".cam-audit.json")
            target.write_bytes(raw)
            recorded[target.name] = raw
            result = await req(VERIFY, path=target.name, expected_sha256=sha256(raw).hexdigest())
            test.assertFalse(result["ok"], (name, result))
            test.assertEqual(result["error"]["code"], "INVALID_AUDIT_REPORT")
            test.assertIn(message, result["error"]["message"])
            if name != "nonfinite":
                test.assertIn(location, result["error"]["message"])
            test.assertNotIn("result", result)

    # Both complementary arcs are real geometry when declared consistently on
    # every level. No source drawing supplied to VERIFY can select between them.
    alternate = deepcopy(forward)
    for depth in range(3):
        path, row = _arc(alternate, depth)
        row["sweep_deg"] -= 360
        path["cut_length_mm"] = _length(path)
    raw = json.dumps(alternate).encode("utf-8")
    name = "consistent-alternate.cam-audit.json"
    (root / name).write_bytes(raw)
    recorded[name] = raw
    test.assertTrue((await _ok(test, req, VERIFY, path=name,
                               expected_sha256=sha256(raw).hexdigest()))["sha256_matches"])
    test.assertEqual(await _ok(test, req, "get_document"), before)
    test.assertEqual({f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}, recorded)


class OnLineArcReadbackTests(unittest.TestCase):
    def test_existing_verify_tool_checks_arc_geometry_and_keeps_inputs(self):
        with TemporaryDirectory() as folder:
            ws = Path(folder).resolve()
            command = Commands()
            server = make_server(ws)

            def call(workspace, name, kwargs):
                try:
                    return {"ok": True, "result": command.call_local(name, kwargs, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **kwargs):
                return (await server.call_tool(tool, kwargs)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=call):
                asyncio.run(exercise_on_line_arc_readback(self, request, ws))
