"""Independent SVG geometry checks using the two source R12 plaques."""

import asyncio
from copy import deepcopy
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.paired_plaque_review import render_paired_plaque_review
from test_ai_2d_roundtrip import guard
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12, setup_jobs
from test_paired_plaque_setup import SAVE, RECIPE

TOOL = "render_paired_plaque_setup_review"
NS = "{http://www.w3.org/2000/svg}"
B_LABEL = 'B <script>x</script> & "木牌"'


def inputs():
    jobs = setup_jobs()
    jobs[1]["label"] = B_LABEL
    choices = [{"label":"A 木牌", "engraving_level_index":0, "profile_level_index":1},
               {"label":B_LABEL, "engraving_level_index":0, "profile_level_index":2}]
    return jobs, choices


def points(data):
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", data)]


def assert_svg(test, result, order):
    test.assertEqual(result["scope"], "offline_paired_plaque_setup_review_only")
    test.assertEqual((result["units"], result["machine_acceptance"], result["cross_piece_transitions"]),
                     ("mm", "not_assessed", "not_generated"))
    test.assertEqual(result["svg_media_type"], "image/svg+xml")
    test.assertEqual([j["label"] for j in result["jobs"]], order)
    svg = result["svg"]
    test.assertNotIn("<script>", svg)
    test.assertIn("&lt;script&gt;x&lt;/script&gt; &amp;", svg)
    tree = ET.fromstring(svg)
    test.assertTrue(all(element.tag.removeprefix(NS) in
                        {"svg","title","desc","g","rect","text","path","circle"} for element in tree.iter()))
    test.assertTrue(all(not any(key.startswith("on") or key.endswith("href") for key in e.attrib)
                        for e in tree.iter()))
    ids = {e.get("id"):e for e in tree.iter() if e.get("id")}
    test.assertEqual(len(ids), sum("id" in e.attrib for e in tree.iter()))

    # A has 70 mm stock width, B is 75 mm. In a 432-unit plotting area
    # the narrower stock must be only 403.2 units wide, not fill to 432.
    scale = 432/75
    test.assertEqual(result["pixels_per_mm"], scale)
    test.assertEqual(float(tree.get("data-pixels-per-mm")), scale)
    truth = {
        "A 木牌": ([10,-5],[-5,-5,65,25],[(24,15),(36,15)],(30,8),[(10,10),(50,10)],[-.5,-2],[0,1]),
        B_LABEL: ([165,-3],[-5,-5,70,25],[(29,13),(41,13)],(35,6),[(15,8),(55,8)],[-.25,-2.25],[0,2]),
    }

    for i, (label, job) in enumerate(zip(order, result["jobs"], strict=True), 1):
        origin, stock, line, arc, holes, depths, indexes = truth[label]
        test.assertEqual((job["work_origin_mm"], job["stock_bounds_mm"]), (origin, stock))
        test.assertEqual([s["z_mm"] for s in job["stages"]], depths)
        test.assertEqual([s["level_index"] for s in job["stages"]], indexes)
        test.assertEqual([s["cut_path_count"] for s in job["stages"]], [2,3])
        prefix = f"plaque-{i}"
        test.assertEqual(ids[prefix].find(f"{NS}text[@class='part-label']").text, f"{i} · {label}")
        engraving, profile = (ids[f"{prefix}-{part}"] for part in ("engraving", "profile"))
        stock1 = engraving.find(f"{NS}rect[@class='stock']")
        stock2 = profile.find(f"{NS}rect[@class='stock']")
        test.assertEqual(stock1.attrib, stock2.attrib)
        w, h = 75 if label == B_LABEL else 70, 30
        test.assertAlmostEqual(float(stock1.get("width")), w*scale)
        test.assertAlmostEqual(float(stock1.get("height")), h*scale)
        # Independently invert actual SVG coordinates into each workpiece's own XY frame.
        x0 = 25+(432-w*scale)/2
        y0 = 73+(233-h*scale)/2

        def xy(a, b):
            return (round(-5+(a-x0)/scale, 9), round(25-(b-y0)/scale, 9))

        def d(id):
            return ids[id].get("d")

        line_svg = d(prefix+"-engraving-cut-1")
        a,b,c,d2 = points(line_svg)
        test.assertEqual((xy(a,b),xy(c,d2)), tuple(line))
        arc_svg = d(prefix+"-engraving-cut-2")
        test.assertIn(" A ", arc_svg)
        x,y,rx,ry,rotation,large,sweep,ex,ey = points(arc_svg)
        test.assertAlmostEqual(rx/scale, 4)
        test.assertEqual(rx,ry)
        test.assertEqual((rotation,large,sweep), (0,0,0))
        rgt, lft = xy(x,y), xy(ex,ey)
        test.assertEqual((rgt,lft), ((arc[0]+4,arc[1]),(arc[0]-4,arc[1])))
        test.assertEqual(((rgt[0]+lft[0])/2,rgt[1]), arc)
        # Orientation plus endpoints recovers the upward arc; verify no
        # linking cut and the only dotted mark transfer starts at its own line's end.
        transfers = engraving.find(f"{NS}g[@class='travel']")
        single, = list(transfers)
        tx,ty,ux,uy = points(single.get("d"))
        test.assertEqual((xy(tx,ty),xy(ux,uy)), (line[1],rgt))
        for hole_index, center in enumerate(holes, 1):
            circle = ids[f"{prefix}-profile-cut-{hole_index}"]
            test.assertEqual(xy(float(circle.get("cx")),float(circle.get("cy"))), center)
            test.assertAlmostEqual(float(circle.get("r"))/scale, 2)
        outline = ids[prefix+"-profile-cut-3"].get("d")
        test.assertTrue(outline.endswith("Z"))
        test.assertEqual(outline.count(" A "), 2)
        for level, panel in zip(depths, (engraving,profile), strict=True):
            test.assertIn(f"Z = {level:g} mm", "".join(panel.itertext()))
            for travel in panel.find(f"{NS}g[@class='travel']"):
                aa,bb,cc,dd = points(travel.get("d"))
                for loc in [xy(aa,bb),xy(cc,dd)]:
                    test.assertTrue(stock[0] <= loc[0] <= stock[2] and stock[1] <= loc[1] <= stock[3])
    object_groups = [g for g in tree.iter(NS+"g") if g.get("id") in {"plaque-1","plaque-2"}]
    test.assertEqual(len(object_groups), 2)
    test.assertEqual([len([g for g in row if g.tag == NS+"g"]) for row in object_groups], [2,2])


async def exercise_paired_plaque_review(test, request, root):
    async def ok(method, **args):
        result = await request(method, **args)
        test.assertTrue(result["ok"], result)
        return result["result"]

    async def reject(code, **args):
        result = await request(TOOL, **args)
        test.assertFalse(result["ok"], result)
        test.assertNotIn("result", result)
        test.assertEqual(result["error"]["code"], code, result)

    async def state():
        doc = await ok("get_document")
        return doc, await ok("get_selection", document_id=doc["document_id"]), await ok("cam_list", document_id=doc["document_id"])

    existing = {p.name for p in root.iterdir()}
    independently_write_r12(root / DXF)
    before_dxf = (root / DXF).read_bytes()
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True,
             **guard((await state())[0]))
    g = guard((await state())[0])
    await ok("save_project_as", path=PROJECT, **g)
    before_cad = (root / PROJECT).read_bytes()
    jobs, choices = inputs()
    a = await ok(SAVE, output_path=RECIPE, jobs=jobs, **g)
    reverse_name = "backwards.paired-plaque-setup.json"
    b = await ok(SAVE, output_path=reverse_name, jobs=jobs[::-1], **g)
    before_recipes = {(root / name): (root / name).read_bytes() for name in (RECIPE,reverse_name)}
    fresh = await ok("open_project", path=PROJECT, **g)
    before = await state()
    params = {"path":RECIPE, "expected_sha256":a["recipe_sha256"], "selections":choices[::-1], **guard(fresh)}
    result = await ok(TOOL, **params)
    test.assertEqual(result["document_id"], fresh["document_id"])
    test.assertEqual(result["recipe_sha256"], a["recipe_sha256"])
    assert_svg(test, result, ["A 木牌", B_LABEL])
    test.assertEqual(await ok(TOOL, **(params | {"selections":choices})), result)
    reverse = await ok(TOOL, **(params | {"path":reverse_name,"expected_sha256":b["recipe_sha256"]}))
    assert_svg(test, reverse, [B_LABEL, "A 木牌"])
    await reject("STALE_DOCUMENT", **(params | g))
    await reject("PAIRED_SETUP_SHA_MISMATCH", **(params | {"expected_sha256":b["recipe_sha256"]}))
    await reject("PAIRED_REVIEW_LABEL_MISMATCH", **(params | {"selections":[choices[0], choices[1] | {"label":"B 木牌"}]}))
    await reject("PLAQUE_REVIEW_LEVEL_OUT_OF_RANGE",
                 **(params | {"selections":[choices[0], choices[1] | {"profile_level_index":3}]}))
    test.assertEqual(await state(), before)

    current = await ok("inspect_saved_paired_plaque_setup", path=RECIPE, expected_sha256=a["recipe_sha256"], **guard(fresh))
    line_id, = current["preview"]["jobs"][1]["preview"]["roles"]["line"]["entities"]
    await ok("move_entities", entity_ids=[line_id["entity_id"]], delta_mm=[.25,0], **guard(fresh))
    changed = await state()
    await reject("PAIRED_SETUP_SOURCE_MISMATCH", **(params | guard(changed[0])))
    test.assertEqual(await state(), changed)
    test.assertEqual((root / DXF).read_bytes(), before_dxf)
    test.assertEqual((root / PROJECT).read_bytes(), before_cad)
    test.assertEqual({p.name for p in root.iterdir()}, existing | {DXF,PROJECT,RECIPE,reverse_name})
    for p, raw in before_recipes.items():
        test.assertEqual(p.read_bytes(), raw)


class PairedPlaqueReviewTests(unittest.TestCase):
    def test_same_scale_svg_independent_coordinates_and_reversed_jobs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok":True, "result":cmd.call_local(tool, args, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_paired_plaque_review(self,request,root))

    def test_tiny_projection_output_cap_and_file_rewrite_reject_whole_svg(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd = Commands()
            independently_write_r12(root / DXF)
            cmd.import_dxf(root / DXF, source_unit="mm", preserve_layer_state=True, **cmd.guard())
            cmd.save_project_as(root / PROJECT, **cmd.guard())
            jobs, choices = inputs()

            def save(rows, name):
                result = cmd.save_paired_plaque_setup(workspace=root, output_path=name, jobs=rows, **cmd.guard())
                return dict(workspace=root, path=name, expected_sha256=result["recipe_sha256"],
                            selections=choices, **cmd.guard())

            path = root / RECIPE
            args = save(jobs,RECIPE)
            raw = path.read_bytes()
            widened = deepcopy(jobs)
            widened[1]["stock_bounds_mm"] = [-1e6,-5,1e6,25]
            wide_args = save(widened,"wide."+RECIPE)
            before = cmd.document.drawing, cmd.get_document(), set(root.iterdir())

            def mutate(*args):
                result = render_paired_plaque_review(*args)
                path.write_bytes(raw+b" ")
                return result

            with self.assertRaises(WorkbenchError) as tiny:
                cmd.render_paired_plaque_setup_review(**wide_args)
            self.assertEqual(tiny.exception.code, "UNRENDERABLE_PLAQUE_REVIEW")
            byte_count = len(cmd.render_paired_plaque_setup_review(**args)["svg"].encode("utf-8"))
            with patch("engraving.paired_plaque_review.MAX_PAIRED_REVIEW_BYTES", byte_count):
                self.assertEqual(len(cmd.render_paired_plaque_setup_review(**args)["svg"].encode("utf-8")), byte_count)
            with patch("engraving.paired_plaque_review.MAX_PAIRED_REVIEW_BYTES", byte_count-1):
                with self.assertRaises(WorkbenchError) as capped:
                    cmd.render_paired_plaque_setup_review(**args)
                self.assertEqual(capped.exception.code,"PAIRED_REVIEW_LIMIT")
            with patch("engraving.paired_plaque_review.render_paired_plaque_review",side_effect=mutate):
                with self.assertRaises(WorkbenchError) as changed:
                    cmd.render_paired_plaque_setup_review(**args)
                self.assertEqual(changed.exception.code,"PAIRED_SETUP_FILE_CHANGED")
            self.assertEqual(path.read_bytes(),raw+b" ")
            self.assertEqual((cmd.document.drawing,cmd.get_document(),set(root.iterdir())),before)

    def test_strict_tool_has_no_output_path_or_guessed_depth(self):
        async def attempt():
            server = make_server(Path("."))
            g = Commands().guard()
            _, choices = inputs()
            args = dict(path=RECIPE,expected_sha256="a"*64,selections=choices,**g)
            for bad in [
                {"selections":choices[:1]}, {"selections":choices+[choices[0]]},
                {"selections":[choices[0], choices[1] | {"engraving_level_index":True}]},
                {"selections":[choices[0], choices[1] | {"profile_level_index":-1}]},
                {"selections":[choices[0], choices[1] | {"stage":"guess"}]},
                {"output_path":"review.svg"}, {"expected_sha256":"not-checked"},
            ]:
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(attempt())
            wire.assert_not_called()
        cmd = Commands()
        with self.assertRaises(WorkbenchError) as duplicate:
            cmd.render_paired_plaque_setup_review(
                workspace=Path("."), path=RECIPE, expected_sha256="a"*64,
                selections=[inputs()[1][0]]*2, **cmd.guard())
        self.assertEqual(duplicate.exception.code, "INVALID_ARGUMENT")
