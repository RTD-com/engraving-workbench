"""A portable manual measurement record; no original files or controller needed."""

import asyncio
from hashlib import sha256
import json
import os
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.storage import write_part_measurement_report
from test_ai_2d_roundtrip import guard, write_plate
from test_part_measurements import check_row


TOOL = "save_part_measurement_report"
SUFFIX = ".part-measurements.json"


async def exercise_measurement_report(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, **fields):
        reply = await request(TOOL, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code)

    async def snapshot():
        doc = await ok("get_document")
        return doc, await ok("get_selection", document_id=doc["document_id"])

    source, project = workspace / "report-input.dxf", workspace / "report-source.cad.json"
    write_plate(source)
    original = source.read_bytes()
    imported = await ok("import_dxf", path=source.name, source_unit="mm", **guard(await ok("get_document")))
    await ok("save_project_as", path=project.name, **guard(imported))
    saved = project.read_bytes()
    before = await snapshot()
    fields = guard(before[0])
    outline, = (await ok("list_entities", layer="OUTLINE", **fields))["entities"]
    shape_info = {}
    for row in (await ok("list_entities", layer="HOLES", **fields))["entities"] + [outline]:
        entity = await ok("get_entity", document_id=fields["document_id"], entity_id=row["id"])
        shape_info[row["id"]] = {k: v for k, v in entity.items() if k not in {"color", "layer"}}
    hole_ids = {tuple(row["center"]): key for key, row in shape_info.items() if row["type"] == "CIRCLE"}
    left, right, unused = (hole_ids[(15, 15)], hole_ids[(85, 15)], hole_ids[(85, 45)])
    outline_id = outline["id"]
    rows = [
        check_row("width", "rectangle_width", [outline_id], 100.1),
        check_row("spacing", "circle_center_distance", [left, right], 70),
        check_row("height", "rectangle_height", [outline_id], nextafter(60.1, float("inf"))),
        check_row("hole", "circle_diameter", [left]),
    ]
    rows[-1].pop("observed_mm")
    args = fields | {"units": "mm", "checks": rows}
    result = await ok("check_part_measurements", **args)

    def read(name, receipt):
        raw = (workspace / name).read_bytes()
        test.assertTrue(raw.endswith(b"\n"))
        test.assertEqual(sha256(raw).hexdigest(), receipt["sha256"])
        test.assertEqual(receipt["bytes_written"], len(raw))
        test.assertEqual(receipt["filename"], Path(name).name)
        return json.loads(raw), raw

    first = "board" + SUFFIX
    receipt = await ok(TOOL, output_path=first, **args)
    archive, raw = read(first, receipt)
    # Independently reproduce the scope of the fingerprint from explicit original entities.
    selected = [shape_info[key] for key in sorted({outline_id, left, right})]
    shape_bytes = json.dumps(selected, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    digest = sha256(shape_bytes).hexdigest()
    test.assertEqual(archive, result | {"schema_version": 1, "format": "engraving-workbench-part-measurements",
                                       "measurement_source": "manual_input_only", "geometry_sha256": digest})
    test.assertEqual(receipt["geometry_sha256"], digest)
    test.assertEqual((receipt["schema_version"], receipt["check_count"], receipt["all_passed"]), (1, 4, False))
    test.assertEqual((receipt["document_id"], receipt["revision"]), (fields["document_id"], fields["expected_revision"]))
    test.assertEqual(archive["units"], "mm")
    test.assertEqual([row["nominal_mm"] for row in archive["checks"]], [100, 70, 60, 10])
    test.assertEqual([row["check_id"] for row in archive["checks"]], ["width", "spacing", "height", "hole"])
    test.assertEqual([row["status"] for row in archive["checks"]], ["pass", "pass", "out_of_tolerance", "unmeasured"])
    test.assertEqual(archive["checks"][2]["deviation_exact_mm"], "0.10000000000001")
    test.assertIsNone(archive["checks"][-1]["observed_mm"])
    test.assertNotIn(source.name.encode(), raw)
    test.assertNotIn(project.name.encode(), raw)
    test.assertNotIn(str(workspace).encode(), raw)
    test.assertEqual(await snapshot(), before)

    (workspace / "records").mkdir()
    second = "records/四孔板" + SUFFIX
    repeated = await ok(TOOL, output_path=second, **args)
    test.assertEqual(read(second, repeated)[1], raw)
    reordered = "reordered" + SUFFIX
    diff = await ok(TOOL, output_path=reordered, **(args | {"checks": list(reversed(rows))}))
    test.assertNotEqual(diff["sha256"], receipt["sha256"])
    test.assertEqual(read(reordered, diff)[0]["geometry_sha256"], digest)
    template = "unmeasured" + SUFFIX
    pending = await ok(TOOL, output_path=template, **(args | {"checks": [rows[-1]]}))
    test.assertEqual(read(template, pending)[0]["counts"], {"pass": 0, "out_of_tolerance": 0, "unmeasured": 1})

    paths = set(workspace.iterdir())
    await reject("OUTPUT_EXISTS", output_path=first, **args)
    await reject("PATH_OUTSIDE_WORKSPACE", output_path="../escape" + SUFFIX, **args)
    await reject("INVALID_FILE", output_path="does-not-replace.cad.json", **args)
    await reject("IO_ERROR", output_path="absent/out" + SUFFIX, **args)
    await reject("UNKNOWN_ENTITY", output_path="unknown" + SUFFIX,
                 **(args | {"checks": [rows[0] | {"entity_ids": ["not-present"]}]}))
    await reject("INVALID_ARGUMENT", output_path="repeat" + SUFFIX, **(args | {"checks": [rows[0]] * 2}))
    test.assertEqual(set(workspace.iterdir()), paths)
    test.assertEqual((workspace / first).read_bytes(), raw)
    test.assertEqual(await snapshot(), before)

    await ok("move_entities", entity_ids=[unused], delta_mm=[2, 0], **fields)
    unselected_moved = await snapshot()
    await reject("STALE_DOCUMENT", output_path="stale" + SUFFIX, **args)
    args_now = args | guard(unselected_moved[0])
    current = "new-revision" + SUFFIX
    unchanged_binding = await ok(TOOL, output_path=current, **args_now)
    test.assertEqual(read(current, unchanged_binding)[0]["geometry_sha256"], digest)
    test.assertNotEqual(unchanged_binding["sha256"], receipt["sha256"])
    # Move both hole centres together: width, height, diameter and spacing do not
    # change, but the selected geometry binding must distinguish the new drawing.
    await ok("move_entities", entity_ids=[left, right], delta_mm=[1, 0], **guard(unselected_moved[0]))
    selected_moved = await snapshot()
    moved = "moved-holes" + SUFFIX
    changed = await ok(TOOL, output_path=moved, **(args | guard(selected_moved[0])))
    current_archive, _ = read(moved, changed)
    test.assertNotEqual(changed["geometry_sha256"], digest)
    test.assertEqual(current_archive["checks"], archive["checks"])
    test.assertEqual(await snapshot(), selected_moved)
    test.assertEqual(project.read_bytes(), saved)
    test.assertEqual(source.read_bytes(), original)
    test.assertEqual((workspace / first).read_bytes(), raw)
    test.assertFalse(any(workspace.rglob(".engraving-*.tmp")))
    test.assertFalse(any(workspace.rglob(".engraving-*.json")))


class PartMeasurementReportTests(unittest.TestCase):
    def test_archive_four_hole_plate_at_the_mcp_command_boundary(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            commands, server = Commands(), make_server(workspace)

            def dispatch(ws, tool, fields):
                try:
                    if tool == TOOL:
                        drawing = commands.document.drawing
                        state = commands.get_document()
                        history = tuple(commands.document._history)
                        try:
                            with (patch.object(commands, "_changed", side_effect=AssertionError("no edit")),
                                  patch("engraving.cam.preview", side_effect=AssertionError("no cutter preview"))):
                                return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                        finally:
                            self.assertIs(commands.document.drawing, drawing)
                            self.assertEqual(commands.get_document(), state)
                            self.assertEqual(tuple(commands.document._history), history)
                    return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_measurement_report(self, request, workspace))

    def test_empty_request_and_unsafe_file_names_write_nothing(self):
        for name in ("cad.cad.json", SUFFIX, "board" + SUFFIX.upper(), "CON" + SUFFIX, "com1.old" + SUFFIX, "bad:stream" + SUFFIX,
                     "newline\n" + SUFFIX, "bad*name" + SUFFIX):
            with self.subTest(name=name), TemporaryDirectory() as folder:
                root = Path(folder)
                with self.assertRaises(WorkbenchError) as ex:
                    write_part_measurement_report({"sample": 1}, root / name)
                self.assertEqual(ex.exception.code, "INVALID_FILE")
                self.assertEqual(list(root.iterdir()), [])
        with TemporaryDirectory() as folder:
            commands = Commands()
            with self.assertRaises(WorkbenchError) as ex:
                commands.save_part_measurement_report(Path(folder) / ("empty" + SUFFIX),
                                                      units="mm", checks=[], **commands.guard())
            self.assertEqual(ex.exception.code, "EMPTY_MEASUREMENT_REPORT")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_atomic_writer_leaves_prior_files_and_cleans_up_on_io_failure(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / ("old" + SUFFIX)
            old.write_bytes(b"original")
            new = root / ("new" + SUFFIX)
            with self.assertRaises(WorkbenchError) as ex:
                write_part_measurement_report({"sample": 1}, old)
            self.assertEqual(ex.exception.code, "OUTPUT_EXISTS")
            with patch("engraving.storage.os.fsync", side_effect=OSError("simulated write failure")):
                with self.assertRaises(WorkbenchError) as ex:
                    write_part_measurement_report({"sample": 1}, new)
            self.assertEqual(ex.exception.code, "IO_ERROR")
            with patch("engraving.storage.MAX_PART_MEASUREMENT_REPORT_BYTES", 40):
                with self.assertRaises(WorkbenchError) as ex:
                    write_part_measurement_report({"sample": "long" * 30}, new)
            self.assertEqual(ex.exception.code, "MEASUREMENT_REPORT_LIMIT")
            with patch.object(Path, "read_bytes", return_value=b"simulated corrupt temporary contents"):
                with self.assertRaises(WorkbenchError) as ex:
                    write_part_measurement_report({"sample": 1}, new)
            self.assertEqual(ex.exception.code, "IO_ERROR")

            def arrived_first(_, destination):
                Path(destination).write_bytes(b"other writer")
                raise FileExistsError(destination)

            native_publish = "rename" if os.name == "nt" else "link"
            with patch(f"engraving.storage.os.{native_publish}", side_effect=arrived_first):
                with self.assertRaises(WorkbenchError) as ex:
                    write_part_measurement_report({"sample": 1}, new)
            self.assertEqual(ex.exception.code, "OUTPUT_EXISTS")
            self.assertEqual({p.name: p.read_bytes() for p in root.iterdir()},
                             {old.name: b"original", new.name: b"other writer"})

    def test_mcp_schema_rejects_missing_or_untyped_arguments(self):
        async def exercise():
            server = make_server(Path.cwd())
            tool = next(t for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]),
                             {"output_path", "document_id", "expected_revision", "units", "checks"})
            row = check_row("width", "rectangle_width", ["outline"], 100.1)
            valid = {"output_path": "board" + SUFFIX, "document_id": "doc", "expected_revision": 0,
                     "units": "mm", "checks": [row]}
            cases = [valid | {"checks": []}, valid | {"output_path": 5}, valid | {"overwrite": True},
                     valid | {"checks": [row | {"observed_mm": True}]}, valid | {"units": "inch"},
                     valid | {"checks": [row | {"expected_nominal_mm": 100}]}]
            with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("no dispatch")):
                for args in cases:
                    with self.subTest(args=args), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, args)

        asyncio.run(exercise())
