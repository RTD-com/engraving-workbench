"""Four-hole plate created outside the workbench; no mouse or internal entity IDs."""
import asyncio
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server


CENTERS = [(15, 15), (85, 15), (15, 45), (85, 45)]
CORNERS = [(0, 0), (100, 0), (100, 60), (0, 60)]
SPEC = {"mode": "closed_profile", "tool_diameter_mm": 4, "depth_mm": 2.5, "max_stepdown_mm": 1,
        "safety_z_mm": 5, "stock_bounds_mm": [-5, -5, 105, 65]}


def write_plate(path):
    doc = ezdxf.new("R12")
    for layer, color in (("OUTLINE", 2), ("HOLES", 3)):
        doc.layers.new(layer, dxfattribs={"color": color})
    space = doc.modelspace()
    space.add_polyline2d(CORNERS, close=True, dxfattribs={"layer": "OUTLINE"})
    for center in CENTERS:
        space.add_circle(center, 5, dxfattribs={"layer": "HOLES"})
    doc.saveas(path)


def guard(doc):
    return {"document_id": doc["document_id"], "expected_revision": doc["revision"]}


async def exercise_plate(test, request, workspace):
    """Exercise the same public calls in-process or over the desktop stdio bridge."""
    async def ok(name, **arguments):
        reply = await request(name, **arguments)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refuses(code, name, **arguments):
        reply = await request(name, **arguments)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    source = workspace / "plate-input.dxf"
    project = workspace / "plate-review.cad.json"
    target = workspace / "plate-reviewed.dxf"
    write_plate(source)
    input_bytes = source.read_bytes()
    initial = await ok("get_document")
    doc = await ok("import_dxf", path=source.name, source_unit="mm", preserve_layer_state=True, **guard(initial))
    test.assertNotEqual(initial["document_id"], doc["document_id"])
    test.assertEqual((doc["units"], doc["entity_count"]), ("mm", 5))
    doc_id = doc["document_id"]
    selection = await ok("get_selection", document_id=doc_id)
    test.assertEqual(selection["count"], 0)
    layers = await ok("list_layers", document_id=doc_id)
    test.assertEqual({row["name"]: row["color"] for row in layers["layers"] if row["name"] in {"OUTLINE", "HOLES"}},
                     {"OUTLINE": 2, "HOLES": 3})
    first = await ok("list_entities", layer="holes", limit=2, **guard(doc))
    test.assertEqual(first["next_offset"], 2)
    second = await ok("list_entities", layer="HOLES", limit=2, offset=first["next_offset"], **guard(doc))
    test.assertIsNone(second["next_offset"])
    holes = [item["id"] for item in first["entities"] + second["entities"]]
    test.assertEqual(len(set(holes)), 4)
    test.assertTrue(all(row["layer"] == "HOLES" and row["type"] == "CIRCLE"
                        for row in first["entities"] + second["entities"]))
    outlines = await ok("list_entities", layer="OUTLINE", **guard(doc))
    test.assertEqual(len(outlines["entities"]), 1)
    outline = outlines["entities"][0]["id"]
    ids = [outline, *holes]
    test.assertEqual(await ok("get_selection", document_id=doc_id), selection)
    test.assertEqual(await ok("get_document"), doc)
    bounds = (await ok("measure_bounds", document_id=doc_id, entity_ids=ids))["bounds"]
    test.assertEqual([bounds["width"], bounds["height"]], [100, 60])
    roles = (await ok("cam_inspect", entity_ids=ids, **guard(doc)))["contours"]
    test.assertEqual({row["entity_id"]: row["role"] for row in roles},
                     {outline: "outer", **dict.fromkeys(holes, "hole")})

    async def preview(state):
        return await ok("cam_preview", entity_ids=ids, spec=SPEC, **guard(state))

    async def move_hole(state, dx):
        return await ok("move_entities", entity_ids=holes[:1], delta_mm=[dx, 0], **guard(state))

    async def hole_xy(state):
        return (await ok("get_entity", document_id=state["document_id"], entity_id=holes[0]))["center"]

    prior = await preview(doc)
    edited = await move_hole(doc, 2)
    test.assertEqual(await hole_xy(edited), [17, 15])
    await refuses("STALE_DOCUMENT", "list_entities", layer="HOLES", offset=2, **guard(doc))
    old_commit = {"entity_ids": ids, "spec": SPEC, "plan_hash": prior["plan_hash"], "request_id": "expired"}
    await refuses("STALE_DOCUMENT", "cam_commit", **old_commit, **guard(doc))
    await refuses("PREVIEW_MISMATCH", "cam_commit", **old_commit, **guard(edited))
    test.assertFalse((await ok("cam_list", document_id=doc_id))["operations"])
    back = await ok("undo", **guard(edited))
    test.assertEqual(await hole_xy(back), [15, 15])
    edited = await ok("redo", **guard(back))
    test.assertEqual(await hole_xy(edited), [17, 15])

    plan = await preview(edited)
    test.assertEqual([row["z_mm"] for row in plan["levels"]], [-1, -2, -2.5])
    for level in plan["levels"]:
        paths = level["paths"]
        test.assertEqual([row["entity_id"] for row in paths], [*holes, outline])
        test.assertEqual([row["centerline"]["radius"] for row in paths[:-1]], [3] * 4)
        test.assertEqual(paths[0]["centerline"]["center"], [17, 15])
        outside = paths[-1]["bounds_mm"]
        test.assertEqual([outside[k] for k in ("min_x", "min_y", "max_x", "max_y")], [-2, -2, 102, 62])
    saved = await ok("cam_commit", entity_ids=ids, spec=SPEC, plan_hash=plan["plan_hash"],
                     request_id="plate-reviewed", **guard(edited))
    operation = saved["operation_id"]
    current = await ok("get_document")
    changed = await move_hole(current, 1)
    stale = await ok("cam_get", document_id=doc_id, operation_id=operation)
    test.assertTrue(stale["stale"])
    test.assertIsNone(stale["preview"])
    current = await ok("undo", **guard(changed))
    test.assertEqual(await hole_xy(current), [17, 15])

    written = await ok("save_project_as", path=project.name, **guard(current))
    frozen = project.read_bytes()
    await refuses("OUTPUT_EXISTS", "save_project_as", path=project.name, **guard(written))
    reopened = await ok("open_project", path=project.name, **guard(written))
    test.assertNotEqual(reopened["document_id"], doc_id)
    await refuses("STALE_DOCUMENT", "list_entities", **guard(written))
    inventory = await ok("list_entities", **guard(reopened))
    test.assertEqual({item["id"] for item in inventory["entities"]}, set(ids))
    restored = await ok("cam_get", document_id=reopened["document_id"], operation_id=operation)
    test.assertFalse(restored["stale"])
    test.assertEqual(restored["preview"]["levels"], plan["levels"])

    output = await ok("export_dxf", path=target.name, layer_names=["OUTLINE", "HOLES"], **guard(reopened))
    test.assertEqual((output["units"], output["entity_count"]), ("mm", 5))
    exported = target.read_bytes()
    for occupied in (source, target):
        await refuses("OUTPUT_EXISTS", "export_dxf", path=occupied.name, **guard(reopened))
    test.assertEqual([source.read_bytes(), project.read_bytes(), target.read_bytes()], [input_bytes, frozen, exported])
    reread = ezdxf.readfile(target)
    test.assertEqual(reread.dxfversion, "AC1009")
    shapes = list(reread.modelspace())
    test.assertEqual(len(shapes), 5)
    ring, = (shape for shape in shapes if shape.dxftype() == "POLYLINE")
    test.assertEqual(ring.dxf.layer, "OUTLINE")
    test.assertTrue(ring.is_closed)
    test.assertEqual([tuple(v.dxf.location) for v in ring.vertices], [(*xy, 0) for xy in CORNERS])
    test.assertEqual({(e.dxf.layer, tuple(e.dxf.center), e.dxf.radius)
                      for e in shapes if e.dxftype() == "CIRCLE"},
                     {("HOLES", (*xy, 0), 5) for xy in [(17, 15), *CENTERS[1:]]})
    test.assertEqual((reread.layers.get("OUTLINE").color, reread.layers.get("HOLES").color), (2, 3))


class AI2DRoundTripTests(unittest.TestCase):
    def test_layered_plate_via_public_mcp_tools(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            commands = Commands()
            server = make_server(workspace)

            def dispatch(ws, tool, arguments):
                try:
                    return {"ok": True, "result": commands.call_local(tool, arguments, ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def run(name, **arguments):
                return (await server.call_tool(name, arguments)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_plate(self, run, workspace))

    def test_inventory_is_bounded_and_does_not_select(self):
        c = Commands()
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            write_plate(workspace / "plate.dxf")
            c.call_local("import_dxf", {"path": "plate.dxf", "source_unit": "mm", **c.guard()}, workspace)
            before = c.get_document()
            query = partial(c.list_entities, **c.guard())
            self.assertEqual(query(offset=10**70)["entities"], [])
            self.assertEqual(query(layer="0")["entities"], [])
            for arguments, code in (
                ({"limit": 0}, "INVALID_ARGUMENT"), ({"limit": 101}, "INVALID_ARGUMENT"),
                ({"offset": True}, "INVALID_ARGUMENT"), ({"offset": -1}, "INVALID_ARGUMENT"),
                ({"layer": "missing"}, "UNKNOWN_LAYER"),
            ):
                with self.subTest(arguments=arguments), self.assertRaises(WorkbenchError) as exc:
                    query(**arguments)
                self.assertEqual(exc.exception.code, code)
            c.update_layer("HOLES", off=True, **c.guard())
            self.assertEqual(len(c.list_entities(**c.guard(), layer="HOLES")["entities"]), 4)
            self.assertEqual(c.get_selection(c.document.id)["count"], 0)
            self.assertEqual(c.get_document()["revision"], before["revision"] + 1)
