"""Four-hole plate measurement review through the command and MCP entry points."""
import asyncio
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import Document, Drawing, Entity, WorkbenchError
from engraving.geometry import Arc, Circle, Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.part_measurements import MAX_MEASUREMENT_CHECKS
from test_ai_2d_roundtrip import guard, write_plate


def check_row(key, kind, ids, observed=None, tolerance=0.1):
    return {"check_id": key, "kind": kind, "entity_ids": ids, "tolerance_mm": tolerance, "observed_mm": observed}


async def exercise_measurements(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refused(code, tool, **fields):
        response = await request(tool, **fields)
        test.assertFalse(response["ok"], response)
        test.assertEqual(response["error"]["code"], code)

    async def snapshot():
        doc = await ok("get_document")
        selection = await ok("get_selection", document_id=doc["document_id"])
        return doc, selection, {p.name: p.read_bytes() for p in workspace.iterdir() if p.suffix in {".dxf", ".json"}}

    tool = "check_part_measurements"
    source = workspace / "measure-input.dxf"
    write_plate(source)
    imported = await ok("import_dxf", path=source.name, source_unit="mm", **guard(await ok("get_document")))
    await ok("save_project_as", path="measure.cad.json", **guard(imported))
    before = await snapshot()
    bound = guard(before[0])
    frame, = (await ok("list_entities", layer="OUTLINE", **bound))["entities"]
    holes = {}
    for item in (await ok("list_entities", layer="HOLES", **bound))["entities"]:
        entity = await ok("get_entity", document_id=bound["document_id"], entity_id=item["id"])
        holes[tuple(entity["center"])] = entity["id"]
    left, right = holes[(15, 15)], holes[(85, 15)]
    rows = [
        check_row("width", "rectangle_width", [frame["id"]], 100.1),
        check_row("height", "rectangle_height", [frame["id"]], 59.9),
        check_row("hole", "circle_diameter", [left]),
        check_row("spacing", "circle_center_distance", [left, right], 69.8),
    ]
    rows[2].pop("observed_mm")
    report = await ok(tool, checks=rows, units="mm", **bound)
    test.assertEqual((report["scope"], report["units"], report["check_count"]),
                     ("offline_xy_measurement_comparison_only", "mm", 4))
    test.assertEqual((report["document_id"], report["revision"]),
                     (bound["document_id"], bound["expected_revision"]))
    test.assertEqual([(r["check_id"], r["nominal_mm"], r["observed_mm"], r["deviation_mm"], r["status"])
                      for r in report["checks"]],
                     [("width", 100, 100.1, 0.1, "pass"), ("height", 60, 59.9, -0.1, "pass"),
                      ("hole", 10, None, None, "unmeasured"), ("spacing", 70, 69.8, -0.2, "out_of_tolerance")])
    test.assertEqual([r["deviation_exact_mm"] for r in report["checks"]], ["0.1", "-0.1", None, "-0.2"])
    test.assertEqual(report["counts"], {"pass": 2, "out_of_tolerance": 1, "unmeasured": 1})
    test.assertIs(report["all_passed"], False)

    rows[2]["observed_mm"] = 10
    rows[3]["observed_mm"] = 70
    good = await ok(tool, checks=rows, units="mm", **bound)
    test.assertIs(good["all_passed"], True)
    blank = await ok(tool, checks=[], units="mm", **bound)
    test.assertEqual((blank["check_count"], blank["checks"], blank["all_passed"]), (0, [], False))
    incomplete = await ok(tool, checks=[rows[0], rows[2] | {"observed_mm": None}], units="mm", **bound)
    test.assertEqual((incomplete["counts"]["unmeasured"], incomplete["all_passed"]), (1, False))

    # Excel-style rounded displays cannot change the verdict at either boundary.
    for index, observed in [(0, nextafter(100.1, inf)), (1, nextafter(59.9, -inf))]:
        check = (await ok(tool, checks=[rows[index] | {"observed_mm": observed}],
                          units="mm", **bound))["checks"][0]
        test.assertEqual(check["status"], "out_of_tolerance")
        test.assertGreater(abs(check["deviation_mm"]), check["tolerance_mm"])
    # 60.1 - 60 in binary floating point is larger than 0.1.
    for observed, status in [(59.9, "pass"), (60.1, "pass"),
                             (59.899, "out_of_tolerance"), (60.101, "out_of_tolerance")]:
        result = (await ok(tool, checks=[rows[1] | {"observed_mm": observed}], units="mm", **bound))["checks"][0]
        test.assertEqual(result["status"], status)
    round_trap = check_row("near", "rectangle_width", [frame["id"]],
                           nextafter(1e-8, 0.0), 99.99999999)
    check = (await ok(tool, checks=[round_trap], units="mm", **bound))["checks"][0]
    test.assertEqual(abs(check["deviation_mm"]), check["tolerance_mm"])
    test.assertEqual(check["deviation_exact_mm"], "-99.999999990000000000000001")
    test.assertEqual(check["status"], "out_of_tolerance")
    diagonal = check_row("diagonal", "circle_center_distance", [left, holes[(85, 45)]])
    checked = (await ok(tool, checks=[diagonal], units="mm", **bound))["checks"][0]
    test.assertAlmostEqual(checked["nominal_mm"], 5800 ** 0.5)
    test.assertEqual(checked["entity_ids"], diagonal["entity_ids"])

    await refused("UNKNOWN_ENTITY", tool, checks=[rows[2] | {"entity_ids": ["not-present"]}], units="mm", **bound)
    await refused("INVALID_ARGUMENT", tool, checks=[rows[3] | {"entity_ids": [left, left]}], units="mm", **bound)
    await refused("INVALID_ARGUMENT", tool, checks=[rows[0], rows[0]], units="mm", **bound)
    await refused("UNSUPPORTED_MEASUREMENT_ENTITY", tool,
                  checks=[rows[0] | {"entity_ids": [left]}], units="mm", **bound)
    test.assertEqual(await snapshot(), before)

    await ok("move_entities", entity_ids=[right], delta_mm=[2, 0], **bound)
    moved = await snapshot()
    test.assertNotEqual(moved[0]["revision"], bound["expected_revision"])
    await refused("STALE_DOCUMENT", tool, checks=rows, units="mm", **bound)
    await refused("STALE_DOCUMENT", tool, checks=rows, units="mm",
                  **(guard(moved[0]) | {"document_id": "different"}))
    new = await ok(tool, checks=rows, units="mm", **guard(moved[0]))
    test.assertEqual([r["nominal_mm"] for r in new["checks"]], [100, 60, 10, 72])
    test.assertEqual(new["checks"][3]["status"], "out_of_tolerance")
    test.assertEqual(await snapshot(), moved)
    await ok("undo", **guard(moved[0]))
    undone = await snapshot()
    test.assertTrue(undone[0]["can_redo"])
    restore = await ok(tool, checks=rows, units="mm", **guard(undone[0]))
    test.assertEqual(restore["checks"], good["checks"])
    test.assertEqual(await snapshot(), undone)
    test.assertEqual(undone[2], before[2])


class PartMeasurementTests(unittest.TestCase):
    def test_four_hole_plate_at_the_mcp_command_boundary(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            commands, server = Commands(), make_server(workspace)

            def dispatch(ws, tool, fields):
                try:
                    if tool == "check_part_measurements":
                        state = vars(commands.document).copy()
                        history = tuple(commands.document._history)
                        files = {p.name: p.read_bytes() for p in ws.iterdir()}
                        try:
                            with (patch.object(commands, "_changed", side_effect=AssertionError("must not edit")),
                                  patch("engraving.cam.preview", side_effect=AssertionError("not a cutter preview"))):
                                return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                        finally:
                            self.assertEqual(vars(commands.document), state)
                            self.assertEqual(tuple(commands.document._history), history)
                            self.assertEqual({p.name: p.read_bytes() for p in ws.iterdir()}, files)
                    return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_measurements(self, request, workspace))

    def test_internal_refuses_non_rectangles_arcs_degeneracy_and_invalid_values(self):
        def rect(points, closed=True):
            return Polyline(tuple(Vertex(*point) for point in points), closed)

        commands = Commands()
        commands.document = Document(Drawing(entities=(
            Entity("box", rect([(0.1, 0.1), (0.3, 0.1), (0.3, 0.4), (0.1, 0.4)])),
            Entity("reverse", rect([(0.3, 0.1), (0.1, 0.1), (0.1, 0.4), (0.3, 0.4)])),
            Entity("bow", rect([(0, 0), (4, 4), (0, 4), (4, 0)])),
            Entity("open", rect([(0, 0), (4, 0), (4, 4), (0, 4)], closed=False)),
            Entity("arcbox", rect([(0, 0, 0.5), (4, 0), (4, 4), (0, 4)])),
            Entity("diamond", rect([(2, 0), (4, 2), (2, 4), (0, 2)])),
            Entity("skew", rect([(0, 0), (3, 0), (4, 4), (0, 4)])),
            Entity("arc", Arc((0, 0), 2, 0, 90)), Entity("c1", Circle((0, 0), 2)),
            Entity("c2", Circle((0, 0), 1)), Entity("c3", Circle((3, 4), 1)),
            Entity("small", Circle((3, 4), 1e-12)),
        )))
        args = commands.guard() | {"units": "mm"}
        fn = commands.check_part_measurements
        original = check_row("width", "rectangle_width", ["box"], 0.3)
        self.assertIs(fn(checks=[original], **args)["all_passed"], True)
        self.assertEqual(fn(checks=[original | {"entity_ids": ["reverse"]}], **args)["checks"][0]["nominal_mm"], 0.2)
        self.assertEqual(fn(checks=[check_row("d", "circle_center_distance", ["c3", "c1"])],
                            **args)["checks"][0]["nominal_mm"], 5)
        for entity in ("bow", "open", "arcbox", "diamond", "skew"):
            with self.subTest(entity=entity), self.assertRaises(WorkbenchError) as ex:
                fn(checks=[original | {"entity_ids": [entity]}], **args)
            self.assertEqual(ex.exception.code, "UNSUPPORTED_MEASUREMENT_ENTITY")
        for row, code in [
            (check_row("d", "circle_center_distance", ["c1", "arc"]), "UNSUPPORTED_MEASUREMENT_ENTITY"),
            (check_row("d", "circle_diameter", ["arc"]), "UNSUPPORTED_MEASUREMENT_ENTITY"),
            (check_row("d", "circle_center_distance", ["c1", "c2"]), "INVALID_NOMINAL_LENGTH"),
            (check_row("d", "circle_diameter", ["small"]), "INVALID_NOMINAL_LENGTH"),
            (original | {"tolerance_mm": 0.2}, "INVALID_ARGUMENT"),
            (original | {"nominal_mm": 0.3}, "INVALID_ARGUMENT"),
        ]:
            with self.subTest(row=row), self.assertRaises(WorkbenchError) as ex:
                fn(checks=[row], **args)
            self.assertEqual(ex.exception.code, code)
        for field, invalid in [("tolerance_mm", [0, -1, 1e-10, 1001, inf, float("nan"), True, "0.1"]),
                               ("observed_mm", [0, -1, 1e-10, inf, float("nan"), True, "0.1", 1e9 + 1])]:
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(WorkbenchError) as ex:
                    fn(checks=[original | {field: value}], **args)
                self.assertEqual(ex.exception.code, "INVALID_ARGUMENT")
        for invalid in ("cm", "MM", None):
            with self.subTest(units=invalid), self.assertRaises(WorkbenchError):
                fn(checks=[original], **(args | {"units": invalid}))
        with self.assertRaises(WorkbenchError) as ex:
            fn(checks=[original] * (MAX_MEASUREMENT_CHECKS + 1), **args)
        self.assertEqual(ex.exception.code, "TOO_COMPLEX")

    def test_mcp_schema_rejects_coercion_and_unlisted_fields(self):
        async def exercise():
            server = make_server(Path.cwd())
            tool = next(t for t in await server.list_tools() if t.name == "check_part_measurements")
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]), {"document_id", "expected_revision", "units", "checks"})
            defaults = {"document_id": "doc", "expected_revision": 0, "units": "mm", "checks": []}
            row = check_row("dia", "circle_diameter", ["hole"])
            bad_rows = [row | {"tolerance_mm": value} for value in ["0.1", True, 0, inf, float("nan")]]
            bad_rows += [row | {"observed_mm": value} for value in [False, "-0.1", -1]]
            bad_rows += [row | {"check_id": "bad id"}, row | {"entity_ids": [5]},
                         row | {"kind": "arc_radius"}, row | {"pretend": True}]
            cases = [
                {k: v for k, v in defaults.items() if k != "units"},
                defaults | {"units": "cm"}, defaults | {"expected_revision": -1},
                defaults | {"expected_revision": True}, defaults | {"expected_revision": "0"},
                defaults | {"document_id": 5}, defaults | {"pretend": True},
                defaults | {"checks": [row] * (MAX_MEASUREMENT_CHECKS + 1)},
                *(defaults | {"checks": [item]} for item in bad_rows),
            ]
            with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("must not dispatch")):
                for args in cases:
                    with self.subTest(args=args), self.assertRaises(ToolError):
                        await server.call_tool(tool.name, args)

        asyncio.run(exercise())
