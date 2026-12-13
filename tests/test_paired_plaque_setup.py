"""Dual-plaque setup: independent R12 truth and read-only same-project reopen."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12, setup_jobs


SAVE = "save_paired_plaque_setup"
READ = "inspect_saved_paired_plaque_setup"
RECIPE = "pair.paired-plaque-setup.json"


async def exercise_paired_plaque_setup(test, request, root):
    async def ok(method, **arguments):
        reply = await request(method, **arguments)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(method, code, **arguments):
        reply = await request(method, **arguments)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        return reply["error"]["message"]

    async def state():
        doc = await ok("get_document")
        q = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **q), await ok("cam_list", **q)

    initial = {p.name for p in root.iterdir()}
    independently_write_r12(root / DXF)
    source = (root / DXF).read_bytes()
    jobs = setup_jobs()
    imported = await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True,
                        **guard((await state())[0]))
    await reject(SAVE, "PAIRED_SETUP_PROJECT_REQUIRED", output_path=RECIPE, jobs=jobs, **guard(imported))
    await ok("save_project_as", path=PROJECT, **guard(imported))
    drawing = (root / PROJECT).read_bytes()
    start_state = await state()
    g = guard(start_state[0])
    await reject(SAVE, "PATH_OUTSIDE_WORKSPACE", jobs=jobs, output_path="sub/" + RECIPE, **g)
    await reject(SAVE, "PATH_OUTSIDE_WORKSPACE", jobs=jobs, output_path="C:" + RECIPE, **g)
    await reject(SAVE, "INVALID_FILE", jobs=jobs, output_path="output.json", **g)
    # Only the second plaque fails; no recording of the first plaque alone.
    invalid = deepcopy(jobs)
    invalid[1]["minimum_between_marks_mm"] = 1.25
    await reject(SAVE, "CAPSULE_LINE_ARC_CLEARANCE_INSUFFICIENT", jobs=invalid, output_path=RECIPE, **g)
    test.assertEqual({p.name for p in root.iterdir()}, initial | {DXF, PROJECT})
    result = await ok(SAVE, jobs=jobs, output_path=RECIPE, **g)
    raw = (root / RECIPE).read_bytes()
    digest = sha256(raw).hexdigest()
    test.assertEqual(result["recipe_sha256"], digest)
    test.assertEqual((result["schema_version"], result["job_count"], result["bytes_written"]), (1, 2, len(raw)))
    test.assertEqual(result["machine_acceptance"], "not_assessed")
    data = json.loads(raw)
    test.assertEqual(data["project"], PROJECT)
    test.assertEqual(data["jobs"], jobs)
    test.assertEqual(set(data), {"format", "scope", "schema_version", "units", "project", "jobs", "bindings"})
    test.assertEqual([len(row["holes"]["entities"]) for row in data["bindings"]], [2, 2])
    args = dict(path=RECIPE, expected_sha256=digest)
    before = await ok(READ, **args, **g)
    await reject(SAVE, "OUTPUT_EXISTS", jobs=jobs, output_path=RECIPE, **g)
    await reject(READ, "PAIRED_SETUP_SHA_MISMATCH", path=RECIPE, expected_sha256="0"*64, **g)
    test.assertEqual(await state(), start_state)

    # An identical drawing under a different CAD name is not the bound project.
    other = "renamed.cad.json"
    (root / other).write_bytes(drawing)
    different = await ok("open_project", path=other, **g)
    await reject(READ, "PAIRED_SETUP_SOURCE_MISMATCH", **args, **guard(different))
    (root / other).unlink()
    fresh = await ok("open_project", path=PROJECT, **guard(different))
    test.assertNotEqual(fresh["document_id"], g["document_id"])
    await reject(READ, "STALE_DOCUMENT", **args, **g)
    g = guard(fresh)
    reopened_state = await state()
    current = await ok(READ, **args, **g)
    test.assertEqual((current["source_matches"], current["recipe_sha256"], current["machine_acceptance"]),
                     (True, digest, "not_assessed"))
    preview = current["preview"]
    test.assertEqual(preview["document_id"], g["document_id"])
    test.assertEqual((preview["units"], preview["cross_piece_transitions"]), ("mm", "not_generated"))
    test.assertEqual([row["label"] for row in preview["jobs"]], ["A 木牌", "B 木牌"])
    for i, (origin, line_xy, arc_center, hole_xy, mark_z, cut_z) in enumerate([
            ([10,-5], ([24,15],[36,15]), [30,8], ([10,10],[50,10]), -.5, [-1,-2,-2.5]),
            ([165,-3], ([29,13],[41,13]), [35,6], ([15,8],[55,8]), -.25, [-.75,-1.5,-2.25]),
    ]):
        plate = preview["jobs"][i]["preview"]
        test.assertEqual(plate["work_origin_mm"], origin)
        marks, holes_outline = (s["preview"] for s in plate["stages"])
        test.assertNotEqual(marks["plan_hash"],
                            before["preview"]["jobs"][i]["preview"]["stages"][0]["preview"]["plan_hash"])
        level, = marks["levels"]
        test.assertEqual(level["z_mm"], mark_z)
        line, arc = level["paths"]
        test.assertEqual(line["centerline"], {"type": "LINE", "start": line_xy[0], "end": line_xy[1]})
        test.assertEqual(arc["centerline"], {"type": "ARC", "center": arc_center, "radius": 4,
                                            "start_angle": 0, "end_angle": 180})
        safe = 5+i
        test.assertEqual(arc["motions"][0], {"kind": "travel", "from_mm": [*line_xy[1], safe],
                                            "to_mm": [arc_center[0]+4, arc_center[1], safe]})
        test.assertEqual([k["z_mm"] for k in holes_outline["levels"]], cut_z)
        for layer in holes_outline["levels"]:
            test.assertEqual([p["centerline"]["center"] for p in layer["paths"][:2]], list(hole_xy))
            test.assertEqual([p["centerline"]["radius"] for p in layer["paths"][:2]], [2, 2])
    test.assertEqual(await state(), reopened_state)

    # Retain the line identity and length and the entire plaque's bounding box.
    # The moved stroke still previews, but isn't the original geometry.
    b = current["preview"]["jobs"][1]["preview"]["roles"]["line"]["entities"][0]["entity_id"]
    await ok("move_entities", entity_ids=[b], delta_mm=[.25,0], **g)
    modified = await state()
    g = guard(modified[0])
    new = await ok("get_entity", entity_id=b, document_id=g["document_id"])
    test.assertEqual((new["start"], new["end"]), ([194.25,10],[206.25,10]))
    test.assertEqual(new["end"][0]-new["start"][0], 12)
    await ok("preview_capsule_plate_batch_by_role_layers", jobs=jobs, **g)
    message = await reject(READ, "PAIRED_SETUP_SOURCE_MISMATCH", **args, **g)
    test.assertIn("工件 2", message)
    test.assertIn("line", message)
    await reject(SAVE, "PAIRED_SETUP_PROJECT_REQUIRED", jobs=jobs,
                 output_path="changed.paired-plaque-setup.json", **g)
    test.assertEqual(await state(), modified)
    test.assertEqual({p.name for p in root.iterdir()}, initial | {DXF, PROJECT, RECIPE})
    test.assertEqual((root / DXF).read_bytes(), source)
    test.assertEqual((root / PROJECT).read_bytes(), drawing)
    test.assertEqual((root / RECIPE).read_bytes(), raw)


class PairedPlaqueSetupTests(unittest.TestCase):
    def test_save_and_read_two_independent_r12_jobs_without_mutation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok": True, "result": cmd.call_local(tool, args, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_paired_plaque_setup(self, request, root))

    def prepared(self, root, *, second_line_y=10):
        cmd = Commands()
        independently_write_r12(root / DXF, second_line_y=second_line_y)
        cmd.import_dxf(root / DXF, source_unit="mm", preserve_layer_state=True, **cmd.guard())
        cmd.save_project_as(root / PROJECT, **cmd.guard())
        return cmd

    def test_missing_project_never_leaves_an_orphan_recipe(self):
        for moved_when in ("before save", "after preview"):
            with self.subTest(moved_when=moved_when), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cmd = self.prepared(root)
                source, moved = root / PROJECT, root / "moved.cad.json"
                original = source.read_bytes()
                before = cmd.get_document()
                save = dict(workspace=root, output_path=RECIPE, jobs=setup_jobs(), **cmd.guard())
                preview = cmd.preview_capsule_plate_batch_by_role_layers

                def move_after_preview(**kwargs):
                    result = preview(**kwargs)
                    if moved_when == "after preview":
                        source.rename(moved)
                    return result

                if moved_when == "before save":
                    source.rename(moved)
                with patch.object(cmd, "preview_capsule_plate_batch_by_role_layers", side_effect=move_after_preview):
                    with self.assertRaises(WorkbenchError) as caught:
                        cmd.save_paired_plaque_setup(**save)
                self.assertEqual(caught.exception.code, "PAIRED_SETUP_PROJECT_REQUIRED")
                self.assertEqual(set(root.iterdir()), {root / DXF, moved})
                self.assertEqual(moved.read_bytes(), original)
                self.assertEqual(cmd.get_document(), before)
                moved.rename(source)
                cmd.save_paired_plaque_setup(**save)
                self.assertTrue((root / RECIPE).is_file())

    def test_rejects_changed_bytes_structure_role_binding_and_nonliteral_paths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd = self.prepared(root)
            save = dict(workspace=root, output_path=RECIPE, jobs=setup_jobs(), **cmd.guard())
            receipt = cmd.save_paired_plaque_setup(**save)
            target = root / RECIPE
            raw = target.read_bytes()
            data = json.loads(raw)
            controls = [
                (raw.replace(b'"format":', b'"format":"duplicate","format":', 1), "INVALID_PAIRED_SETUP"),
                (raw.replace(b'"schema_version":1', b'"schema_version":true'), "UNSUPPORTED_PAIRED_SETUP_VERSION"),
                (raw.replace(b'"schema_version":1', b'"schema_version":2'), "UNSUPPORTED_PAIRED_SETUP_VERSION"),
                (raw.replace(b'"safety_z_mm":5.0', b'"safety_z_mm":5.0000000000000001'),
                 "INVALID_PAIRED_SETUP"),
                (raw.replace(b'"safety_z_mm":5.0', b'"safety_z_mm":NaN'), "INVALID_PAIRED_SETUP"),
                (json.dumps(dict(data, machine_ready=True)).encode(), "INVALID_PAIRED_SETUP"),
                (json.dumps(dict(data, jobs=data["jobs"]+[data["jobs"][0]])).encode(), "INVALID_PAIRED_SETUP"),
                (json.dumps(dict(data, jobs=data["jobs"][::-1])).encode(), "PAIRED_SETUP_SOURCE_MISMATCH"),
                (json.dumps(dict(data, project="../" + PROJECT)).encode(), "INVALID_PAIRED_SETUP"),
                (b"a"*(32*1024+1), "INVALID_FILE"),
            ]
            before = cmd.get_document(), cmd.document.selection, cmd.document.drawing
            for altered, code in controls:
                with self.subTest(code=code):
                    target.write_bytes(altered)
                    with self.assertRaises(WorkbenchError) as caught:
                        cmd.inspect_saved_paired_plaque_setup(workspace=root, path=RECIPE,
                                                             expected_sha256=sha256(altered).hexdigest(), **cmd.guard())
                    self.assertEqual(caught.exception.code, code)
                    self.assertEqual(target.read_bytes(), altered)
            target.write_bytes(raw)
            read = dict(workspace=root, path=RECIPE, expected_sha256=receipt["recipe_sha256"], **cmd.guard())
            original = cmd.preview_capsule_plate_batch_by_role_layers

            def rewrite(**kwargs):
                result = original(**kwargs)
                target.write_bytes(raw+b" ")
                return result

            with patch.object(cmd, "preview_capsule_plate_batch_by_role_layers", side_effect=rewrite):
                with self.assertRaises(WorkbenchError) as caught:
                    cmd.inspect_saved_paired_plaque_setup(**read)
                self.assertEqual(caught.exception.code, "PAIRED_SETUP_FILE_CHANGED")
            self.assertEqual(target.read_bytes(), raw+b" ")
            target.write_bytes(raw)
            linked = root / ("link." + RECIPE)
            try:
                linked.symlink_to(target)
            except OSError:
                # Windows agents may lack symlink creation permission; the
                # direct Commands integration above still checks portable paths.
                pass
            else:
                with self.assertRaises(WorkbenchError) as read_link:
                    cmd.inspect_saved_paired_plaque_setup(**(read | {"path":linked.name}))
                with self.assertRaises(WorkbenchError) as write_link:
                    cmd.save_paired_plaque_setup(**(save | {"output_path":linked.name}))
                self.assertEqual((read_link.exception.code, write_link.exception.code),
                                 ("INVALID_FILE", "INVALID_FILE"))
                linked.unlink()
            self.assertEqual((cmd.get_document(), cmd.document.selection, cmd.document.drawing), before)
            self.assertEqual({p.name for p in root.iterdir()}, {DXF, PROJECT, RECIPE})
            self.assertEqual(target.read_bytes(), raw)

    def test_exact_geometry_and_far_origin_after_reopen(self):
        for y in (nextafter(10, -inf), 10.0, nextafter(10, inf)):
            with self.subTest(y=y), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cmd = self.prepared(root, second_line_y=y)
                job_a, job_b = setup_jobs()
                job_b |= {"work_origin_mm":[165,-900000], "stock_bounds_mm":[-5,899990,70,900030],
                          "minimum_mark_clearance_mm":3.9}
                save = dict(workspace=root, output_path=RECIPE, jobs=[job_a,job_b], **cmd.guard())
                self.assertEqual(900000+y, 900010)
                if y < 10:
                    with self.assertRaises(WorkbenchError) as caught:
                        cmd.save_paired_plaque_setup(**save)
                    self.assertEqual(caught.exception.code, "CAPSULE_LINE_ARC_CLEARANCE_INSUFFICIENT")
                    self.assertFalse((root / RECIPE).exists())
                    continue
                sha = cmd.save_paired_plaque_setup(**save)["recipe_sha256"]
                # Leave the outline and all source coordinates unchanged,
                # but reverse which endpoint of the line is the start.
                doc_data = json.loads((root / PROJECT).read_bytes())
                line = next(e for e in doc_data["entities"] if e["layer"] == "B_Stroke")
                self.assertEqual((line["start"], line["end"]), ([194,y],[206,y]))
                cmd.open_project(root / PROJECT, **cmd.guard())
                result = cmd.inspect_saved_paired_plaque_setup(workspace=root, path=RECIPE,
                                                               expected_sha256=sha, **cmd.guard())
                gap = result["preview"]["jobs"][1]["preview"]["clearance"]["between_marks"]
                self.assertEqual(gap["work"]["clearance_lower_bound_mm"], 1)
                self.assertEqual(gap["drawing"]["clearance_lower_bound_mm"], y-9)
                line["start"], line["end"] = line["end"], line["start"]
                (root / PROJECT).write_text(json.dumps(doc_data), encoding="utf-8")
                cmd.open_project(root / PROJECT, **cmd.guard())
                before = cmd.document.drawing
                with self.assertRaises(WorkbenchError) as changed:
                    cmd.inspect_saved_paired_plaque_setup(workspace=root, path=RECIPE,
                                                         expected_sha256=sha, **cmd.guard())
                self.assertEqual(changed.exception.code, "PAIRED_SETUP_SOURCE_MISMATCH")
                self.assertIs(cmd.document.drawing, before)
                self.assertEqual(sha256((root / RECIPE).read_bytes()).hexdigest(), sha)

    def test_mcp_schema_requires_digest_and_two_strict_jobs(self):
        async def check():
            s = make_server(Path("."))
            g = Commands().guard()
            a, b = setup_jobs()
            saving = dict(output_path=RECIPE, jobs=[a,b], **g)
            reading = dict(path=RECIPE, expected_sha256="a"*64, **g)
            for tool, args in [
                (SAVE, saving | {"jobs":[a,b,a]}),
                (SAVE, saving | {"jobs":[a, b | {"profile":b["profile"] | {"device_output": True}}]}),
                (SAVE, saving | {"jobs":[a, b | {"safety_z_mm":True}]}),
                (READ, reading | {"expected_sha256":"not-a-digest"}),
                (READ, {k:v for k,v in reading.items() if k != "expected_sha256"}),
                (READ, reading | {"apply":True}),
            ]:
                with self.subTest(tool=tool, args=args), self.assertRaises(ToolError):
                    await s.call_tool(tool, args)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(check())
            wire.assert_not_called()
