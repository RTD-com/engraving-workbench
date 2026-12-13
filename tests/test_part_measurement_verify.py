"""Independent read-back tests with only a synthetic measurement file in the target project."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from math import nextafter
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.part_measurement_verify import verify_part_measurement_report
from engraving.storage import MAX_PART_MEASUREMENT_REPORT_BYTES
from test_ai_2d_roundtrip import write_plate
from test_part_measurement_report import SUFFIX
from test_part_measurements import check_row


TOOL = "verify_part_measurement_report"


def synthetic_reports():
    """Run 079's writer, then remove the original DXF before handing the reports to 080."""
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        src = root / "independent-input.dxf"
        write_plate(src)
        commands = Commands()
        commands.import_dxf(src, source_unit="mm", **commands.guard())
        outline, = [e.id for e in commands.document.drawing.entities if e.layer == "OUTLINE"]
        holes = {e.geometry.center: e.id for e in commands.document.drawing.entities if e.layer == "HOLES"}
        rows = [
            check_row("width", "rectangle_width", [outline], 100.1),
            check_row("height", "rectangle_height", [outline], nextafter(60.1, float("inf"))),
            check_row("hole", "circle_diameter", [holes[(15, 15)]]),
            check_row("spacing", "circle_center_distance", [holes[(15, 15)], holes[(85, 15)]], 70),
            check_row("unrounded", "rectangle_width", [outline], nextafter(1e-8, 0.0), 99.99999999),
        ]
        target = root / ("mixed" + SUFFIX)
        commands.save_part_measurement_report(target, units="mm", checks=rows, **commands.guard())
        good = root / ("passed" + SUFFIX)
        commands.save_part_measurement_report(
            good, units="mm", checks=[rows[0], rows[1] | {"observed_mm": 59.9}], **commands.guard())
        return target.read_bytes(), good.read_bytes()


async def exercise_measurement_verify(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, **fields):
        reply = await request(TOOL, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code)
        test.assertNotIn("untrusted raw value", reply["error"]["message"])

    mixed, passed = synthetic_reports()
    saved = workspace / ("mixed" + SUFFIX)
    saved.write_bytes(mixed)
    ready = workspace / ("passed" + SUFFIX)
    ready.write_bytes(passed)
    doc = await ok("get_document")
    selection = await ok("get_selection", document_id=doc["document_id"])
    test.assertEqual(doc["entity_count"], 0)
    test.assertIsNone(doc["path"])

    trusted = sha256(mixed).hexdigest()
    known = json.loads(mixed)
    result = await ok(TOOL, path=saved.name, expected_sha256=trusted.upper())
    test.assertEqual((result["report_valid"], result["all_passed"], result["sha256_matches"]), (True, False, True))
    test.assertEqual((result["filename"], result["bytes_read"], result["sha256"]), (saved.name, len(mixed), trusted))
    test.assertEqual(result["schema_version"], 1)
    test.assertEqual(result["document_id"], known["document_id"])
    test.assertEqual(result["geometry_sha256"], known["geometry_sha256"])
    test.assertEqual(result["checks"], known["checks"])
    test.assertEqual(result["counts"], {"pass": 2, "out_of_tolerance": 2, "unmeasured": 1})
    test.assertEqual([r["check_id"] for r in result["checks"]], ["width", "height", "hole", "spacing", "unrounded"])
    test.assertEqual(result["checks"][0]["deviation_exact_mm"], "0.1")
    test.assertEqual(result["checks"][1]["deviation_exact_mm"], "0.10000000000001")
    test.assertEqual(result["checks"][-1]["deviation_exact_mm"], "-99.999999990000000000000001")
    test.assertEqual(abs(result["checks"][-1]["deviation_mm"]), result["checks"][-1]["tolerance_mm"])
    test.assertIsNone(result["checks"][2]["observed_mm"])

    all_pass = await ok(TOOL, path=ready.name)
    test.assertEqual((all_pass["report_valid"], all_pass["all_passed"], all_pass["sha256_matches"]), (True, True, None))
    # A coherent false claim can still be internally consistent. A separate trusted SHA
    # detects that the bytes changed; no assertion about the truth of the geometry is made.
    untrusted = workspace / ("different-geometry" + SUFFIX)
    untrusted.write_bytes(json.dumps(known | {"geometry_sha256": "0" * 64}).encode())
    changed = await ok(TOOL, path=untrusted.name)
    test.assertIsNone(changed["sha256_matches"])
    await reject("MEASUREMENT_REPORT_SHA_MISMATCH", path=untrusted.name, expected_sha256=trusted)
    await reject("MEASUREMENT_REPORT_SHA_MISMATCH", path=saved.name, expected_sha256="a" * 64)
    await reject("PATH_OUTSIDE_WORKSPACE", path="../untrusted" + SUFFIX)
    await reject("FILE_NOT_FOUND", path="missing" + SUFFIX)
    await reject("INVALID_FILE", path="source.cad.json")

    forged = workspace / ("forged" + SUFFIX)
    forged.write_bytes(mixed.replace(b'"status":"out_of_tolerance"', b'"status":"pass"', 1))
    duplicate = workspace / ("duplicate" + SUFFIX)
    duplicate.write_bytes(mixed.replace(b'"units":"mm"', b'"units":"mm","units":"mm"', 1))
    unsupported = workspace / ("other-version" + SUFFIX)
    unsupported.write_bytes(mixed.replace(b'"schema_version":1', b'"schema_version":2', 1))
    oversized = workspace / ("oversize" + SUFFIX)
    oversized.write_bytes(b" " * (MAX_PART_MEASUREMENT_REPORT_BYTES + 1))
    # The running Windows desktop owns a lock file. Inventory names, but only
    # hash the report fixtures; the test is not entitled to read a live lock.
    existing_names = {p.name for p in workspace.iterdir()}
    existing = {p.name: p.read_bytes() for p in workspace.iterdir() if p.name.endswith(SUFFIX)}
    await reject("INVALID_MEASUREMENT_REPORT", path=forged.name)
    await reject("INVALID_MEASUREMENT_REPORT", path=duplicate.name)
    await reject("UNSUPPORTED_MEASUREMENT_REPORT_VERSION", path=unsupported.name)
    await reject("MEASUREMENT_REPORT_LIMIT", path=oversized.name)
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual(await ok("get_selection", document_id=doc["document_id"]), selection)
    test.assertEqual({p.name for p in workspace.iterdir()}, existing_names)
    test.assertEqual({p.name: p.read_bytes() for p in workspace.iterdir() if p.name.endswith(SUFFIX)}, existing)


class PartMeasurementVerifyTests(unittest.TestCase):
    def test_record_validity_does_not_require_a_source_project(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def dispatch(ws, tool, fields):
                try:
                    return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            # Check through MCP into the actual core, without starting a desktop IPC server.
            no_access = AssertionError("standalone check must not use a drawing, live measurement or writer")
            with (patch("engraving.mcp_bridge.request_tool", side_effect=dispatch),
                  patch.object(commands, "check_part_measurements", side_effect=no_access),
                  patch.object(commands, "_changed", side_effect=no_access)):
                asyncio.run(exercise_measurement_verify(self, request, root))

    def test_repeated_measurements_must_agree_on_source_geometry(self):
        source, reader = Commands(), Commands()
        board = source.create_polyline([(0, 0), (100, 0), (100, 60), (0, 60)], True,
                                       **source.guard())["entity_id"]
        pair = [source.create_circle((x, 15), 5, **source.guard())["entity_id"] for x in (15, 85)]
        rows = [check_row("width", "rectangle_width", [board], 100.1),
                check_row("height", "rectangle_height", [board], 59.9),
                check_row("ab", "circle_center_distance", pair, 70),
                check_row("ba", "circle_center_distance", pair[::-1], 70.2, 0.25)]
        with TemporaryDirectory() as folder:
            path = Path(folder) / ("repeat" + SUFFIX)
            receipt = source.save_part_measurement_report(path, units="mm", checks=rows, **source.guard())
            before = reader.get_document()
            checked = reader.verify_part_measurement_report(path, receipt["sha256"])
            self.assertTrue(checked["all_passed"])
            original = path.read_bytes()
            for i, changes in (
                (1, {"kind": "rectangle_width"}),  # One width cannot be both 60 and 100.
                (1, {"kind": "circle_diameter"}),  # A rectangle cannot also be a circle.
                (3, {"nominal_mm": 80, "observed_mm": 80.2}),  # Direction cannot change distance.
            ):
                with self.subTest(changes=changes):
                    report = json.loads(original)
                    report["checks"][i].update(changes)
                    payload = json.dumps(report).encode()
                    path.write_bytes(payload)
                    with self.assertRaises(WorkbenchError) as caught:
                        reader.verify_part_measurement_report(path)
                    self.assertEqual(caught.exception.code, "INVALID_MEASUREMENT_REPORT")
                    self.assertEqual(path.read_bytes(), payload)
                    self.assertEqual(reader.get_document(), before)

    def test_rejects_forged_rows_counts_and_noncanonical_numbers(self):
        sample, _ = synthetic_reports()
        valid = json.loads(sample)
        with TemporaryDirectory() as folder:
            path = Path(folder) / ("invalid" + SUFFIX)
            edits = [
                ("root extras", lambda x: x.update(other="untrusted raw value")),
                ("root missing", lambda x: x.pop("units")),
                ("revision bool", lambda x: x.update(revision=True)),
                ("bad geometry hash", lambda x: x.update(geometry_sha256="not a digest")),
                ("false source", lambda x: x.update(measurement_source="machine")),
                ("empty list", lambda x: x.update(checks=[], check_count=0)),
                ("wrong count", lambda x: x.update(check_count=4)),
                ("untruthful counts", lambda x: x["counts"].update(pass_=10)),
                ("integer-like bool", lambda x: x["counts"].update({"pass": True})),
                ("matching keys wrong counts", lambda x: x["counts"].update({"pass": 1, "unmeasured": 2})),
                ("forged all passed", lambda x: x.update(all_passed=True)),
                ("result type", lambda x: x.update(all_passed=0)),
                ("duplicate id", lambda x: x["checks"][1].update(check_id=x["checks"][0]["check_id"])),
                ("untrusted kind", lambda x: x["checks"][0].update(kind="untrusted raw value")),
                ("row extra", lambda x: x["checks"][0].update(unknown="untrusted raw value")),
                ("row missing", lambda x: x["checks"][0].pop("deviation_exact_mm")),
                ("string nominal", lambda x: x["checks"][0].update(nominal_mm="100")),
                ("nonfinite", lambda x: x["checks"][0].update(tolerance_mm=float("inf"))),
                ("wrong observed", lambda x: x["checks"][0].update(observed_mm=101)),
                ("wrong nominal", lambda x: x["checks"][0].update(nominal_mm=99)),
                ("wrong deviation", lambda x: x["checks"][1].update(deviation_mm=0.1)),
                ("rounded exact", lambda x: x["checks"][-1].update(deviation_exact_mm="-99.99999999")),
                ("bool deviation", lambda x: x["checks"][3].update(deviation_mm=False)),
                ("extra precision", lambda x: x["checks"][0].update(nominal_mm=100.00000000000001)),
                ("null observed but delta", lambda x: x["checks"][2].update(deviation_mm=0)),
                ("invalid tolerance", lambda x: x["checks"][2].update(tolerance_mm=10)),
                ("null observed but exact", lambda x: x["checks"][2].update(deviation_exact_mm="0")),
                ("duplicate entity", lambda x: x["checks"][3]["entity_ids"].__setitem__(1, x["checks"][3]["entity_ids"][0])),
                ("empty entity", lambda x: x["checks"][0].update(entity_ids=[" "])),
                ("lone surrogate", lambda x: x["checks"][0].update(entity_ids=["\ud800"])),
            ]
            for label, edit in edits:
                forged = deepcopy(valid)
                edit(forged)
                path.write_bytes(json.dumps(forged).encode())
                before = path.read_bytes()
                with self.subTest(edit=label), self.assertRaises(WorkbenchError) as context:
                    verify_part_measurement_report(path)
                self.assertEqual(context.exception.code, "INVALID_MEASUREMENT_REPORT")
                self.assertNotIn("untrusted raw value", str(context.exception))
                self.assertEqual(path.read_bytes(), before)

    def test_bad_json_nonregular_files_and_optional_hash_validation(self):
        sample, _ = synthetic_reports()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / ("bad" + SUFFIX)
            for bad in (b"\xff", b"{broken}", b"[" * 20 + b"0" + b"]" * 20,
                        b"1e+" + b"9" * 70,
                        sample.replace(b'"status":"pass"', b'"status":"pass","status":"pass"', 1),
                        sample.replace(b'"tolerance_mm":0.1', b'"tolerance_mm":0.100000000000000005', 1)):
                path.write_bytes(bad)
                with self.subTest(sample=bad[:40]), self.assertRaises(WorkbenchError) as context:
                    verify_part_measurement_report(path)
                self.assertEqual(context.exception.code, "INVALID_MEASUREMENT_REPORT")
            path.write_bytes(sample)
            for bad_hash in (True, "", "K" * 64, "a" * 63):
                with self.subTest(bad_hash=bad_hash), self.assertRaises(WorkbenchError) as context:
                    verify_part_measurement_report(path, bad_hash)
                self.assertEqual(context.exception.code, "INVALID_ARGUMENT")
            directory = root / ("dir" + SUFFIX)
            directory.mkdir()
            with self.assertRaises(WorkbenchError) as context:
                verify_part_measurement_report(directory)
            self.assertEqual(context.exception.code, "INVALID_FILE")
            if hasattr(os, "mkfifo"):
                fifo = root / ("fifo" + SUFFIX)
                try:
                    os.mkfifo(fifo)
                except PermissionError:
                    pass
                else:
                    with self.assertRaises(WorkbenchError) as context:
                        verify_part_measurement_report(fifo)
                    self.assertEqual(context.exception.code, "INVALID_FILE")

    def test_strict_mcp_schema_rejects_wrong_arguments(self):
        async def exercise():
            server = make_server(Path.cwd())
            tool = next(t for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]), {"path"})
            for args in ({}, {"path": 5}, {"path": "case", "expected_sha256": "x"},
                         {"path": "case", "expected_sha256": True}, {"path": "case", "write": True}):
                with self.subTest(args=args), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args)

        with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("no dispatch")):
            asyncio.run(exercise())
