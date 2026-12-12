"""Import independent R12 linework and choose exact roles without selecting objects."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_line_arc_preview import arguments as explicit_arguments


TOOL = "preview_capsule_plate_by_role_layers"
EXPLICIT = "preview_capsule_plate_line_arc_then_profile"
DXF = "layered-wood-plaque-r12.dxf"
PROJECT = "layered-wood-plaque.cad.json"
ROLES = {"outline":"body_outline", "holes":"HOLE_drill", "line":"mark_line", "arc":"MARK_arc"}
LAYERS = {"outline":"Body_Outline", "holes":"Hole_Drill", "line":"Mark_Line", "arc":"Mark_Arc"}


def write_synthetic_dxf(path):
    dxf = ezdxf.new("R12")
    for layer in (*LAYERS.values(), "Notes", "Empty", "Box"):
        dxf.layers.new(layer)
    model = dxf.modelspace()
    model.add_polyline2d([(20,-5,0),(60,-5,1),(60,15,0),(20,15,1)], format="xyb",
                         close=True, dxfattribs={"layer":LAYERS["outline"]})
    # Deliberately put the right hole first in the source file.
    for x in (60,20):
        model.add_circle((x,5), 4, dxfattribs={"layer":LAYERS["holes"]})
    model.add_line((34,10), (46,10), dxfattribs={"layer":LAYERS["line"]})
    model.add_arc((40,3), 4, 0, 180, dxfattribs={"layer":LAYERS["arc"]})
    model.add_arc((42,5), 2, 0, 180, dxfattribs={"layer":"Notes"})
    model.add_polyline2d([(10,-5),(70,-5),(70,15),(10,15)], close=True, dxfattribs={"layer":"Box"})
    dxf.saveas(path)


def layer_arguments(doc):
    args = explicit_arguments(doc, "outline", ["left","right"], "line", "arc")
    return {k:v for k,v in args.items() if k not in (
        "outline_entity_id","hole_entity_ids","line_entity_id","arc_entity_id")} | {"role_layers":ROLES}


async def exercise_capsule_layer_workflow(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *labels):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        for label in labels:
            test.assertIn(label, reply["error"]["message"])

    async def ctx():
        return guard(await ok("get_document"))

    async def state():
        doc = await ok("get_document")
        key = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **key), await ok("cam_list", **key)

    before = {p.name for p in root.iterdir()}
    write_synthetic_dxf(root/DXF)
    original = (root/DXF).read_bytes()
    preflight = await ok("preflight_dxf", path=DXF, source_unit="mm")
    test.assertTrue(preflight["ready_to_import"],preflight)
    test.assertEqual((preflight["dxf_version"],preflight["units"]["source"],preflight["units"]["scale_to_mm"]),
                     ("AC1009","explicit",1))
    doc = await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True, **(await ctx()))
    test.assertEqual(doc["entity_count"],7)
    reference = await state()
    test.assertEqual(reference[1]["count"],0)
    probe = await ok(TOOL, **layer_arguments(reference[0]))
    test.assertEqual(probe["role_resolution"],"explicit_layers_of_current_drawing")
    test.assertEqual(await state(),reference)
    resolved = probe["roles"]
    test.assertEqual({role: info["layer"] for role,info in resolved.items()},LAYERS)
    test.assertEqual({role:[m["type"] for m in info["entities"]] for role,info in resolved.items()},
                     {"outline":["POLYLINE"],"holes":["CIRCLE","CIRCLE"],"line":["LINE"],"arc":["ARC"]})
    border = resolved["outline"]["entities"][0]["entity_id"]
    left,right = [m["entity_id"] for m in resolved["holes"]["entities"]]
    line = resolved["line"]["entities"][0]["entity_id"]
    arc = resolved["arc"]["entities"][0]["entity_id"]
    ordered = (await ok("list_entities",layer=LAYERS["holes"],**guard(doc)))["entities"]
    test.assertEqual([item["id"] for item in ordered],[right,left])
    for entity,xy in ((left,[20,5]),(right,[60,5])):
        test.assertEqual((await ok("get_entity", entity_id=entity, document_id=doc["document_id"]))["center"],xy)

    explicit = await ok(EXPLICIT, **explicit_arguments(doc,border,[left,right],line,arc))
    test.assertEqual(probe,{**explicit, "role_resolution":probe["role_resolution"],"roles":resolved})
    test.assertEqual(probe["clearance"]["between_marks"]["clearance_lower_bound_mm"],1)
    mark,cut = [s["preview"] for s in probe["stages"]]
    test.assertEqual([(p["entity_id"],p["centerline"]["type"]) for p in mark["levels"][0]["paths"]],
                     [(line,"LINE"),(arc,"ARC")])
    test.assertEqual(mark["levels"][0]["z_mm"],-.5)
    test.assertEqual([row["z_mm"] for row in cut["levels"]],[-1,-2,-2.5])
    test.assertTrue(all([p["entity_id"] for p in layer["paths"]] == [left,right,border] for layer in cut["levels"]))

    # Unrelated selected geometry is irrelevant, and a locked-but-visible
    # intended layer is still eligible for a read-only preview.
    unrelated = (await ok("create_line",start_mm=[-20,-20],end_mm=[-10,-13],layer="Notes",
                          **(await ctx())))["entity_id"]
    await ok("update_layer", name=LAYERS["holes"], locked=True, **(await ctx()))
    await ok("save_project_as", path=PROJECT, **(await ctx()))
    baseline = await state()
    saved = (root/PROJECT).read_bytes()
    args = layer_arguments(baseline[0])
    test.assertEqual([x["id"] for x in baseline[1]["entities"]],[unrelated])
    test.assertEqual((await ok(TOOL, **args))["roles"],resolved)
    await reject("CAPSULE_ROLE_LAYER_DUPLICATE",args | {"role_layers":ROLES | {"arc":"MARK_LINE"}}, "半圆", "不同图层")
    await reject("CAPSULE_ROLE_LAYER_MISSING",args | {"role_layers":ROLES | {"holes":"DoesNotExist"}}, "圆孔")
    await reject("CAPSULE_ROLE_ENTITY_COUNT",args | {"role_layers":ROLES | {"arc":"EMPTY"}}, "半圆","实际有 0")
    await reject("CAPSULE_ROLE_ENTITY_TYPE",args | {"role_layers":ROLES | {"arc":"BOX"}}, "半圆", "独立圆弧")
    await reject("UNSUPPORTED_CAPSULE_OUTLINE",args | {"role_layers":ROLES | {"outline":"Box"}}, "半圆")
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    test.assertEqual(await state(),baseline)

    await ok("create_line", start_mm=[34,9.5],end_mm=[46,9.5],layer=LAYERS["line"], **(await ctx()))
    duplicated = await state()
    await reject("CAPSULE_ROLE_ENTITY_COUNT",layer_arguments(duplicated[0]), "直刻线", "实际有 2")
    test.assertEqual(await state(),duplicated)
    await ok("undo",**(await ctx()))
    await ok("update_layer",name=LAYERS["arc"],frozen=True,**(await ctx()))
    hidden = await state()
    await reject("CAPSULE_ROLE_LAYER_HIDDEN",layer_arguments(hidden[0]),"半圆","隐藏或冻结")
    test.assertEqual(await state(),hidden)
    await ok("undo",**(await ctx()))
    reopened = await ok("open_project", path=PROJECT, **(await ctx()))
    test.assertNotEqual(reopened["document_id"],baseline[0]["document_id"])
    test.assertEqual((await ok(TOOL, **layer_arguments(reopened)))["clearance"],probe["clearance"])
    test.assertEqual((await ok(TOOL, **layer_arguments(reopened)))["roles"],resolved)
    test.assertEqual((await state())[2]["operations"],[])
    test.assertEqual({p.name for p in root.iterdir()},before | {DXF,PROJECT})
    test.assertEqual((root/DXF).read_bytes(),original)
    test.assertEqual((root/PROJECT).read_bytes(),saved)


class CapsuleLayerWorkflowTests(unittest.TestCase):
    def test_synthetic_r12_resolves_exact_roles_and_reuses_preview(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"original")
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method, **args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_layer_workflow(self,request,root))
            self.assertEqual(marker.read_bytes(),b"original")

    def test_strict_schema_has_four_layer_names_and_disallows_actions(self):
        async def exercise():
            server = make_server(Path("."))
            spec = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            args = layer_arguments({"document_id":"doc","revision":0})
            self.assertEqual(set(spec["required"]),set(args))
            self.assertFalse(spec["additionalProperties"])
            del_arc = {k:v for k,v in ROLES.items() if k!="arc"}
            for fields in ({"role_layers":del_arc},{"role_layers":ROLES | {"note":"NOTE"}},
                           {"role_layers":ROLES | {"holes":True}},{"commit":True},
                           {"archive_path":"not-written.json"},{"path":"not-read.dxf"}):
                with self.subTest(fields=fields),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | fields)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
