"""Round trip one explicit offline recipe without editing the design."""

import asyncio
from hashlib import sha256
import json
from math import dist, pi, sqrt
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
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import LENGTH, MID, ORIGIN, SOURCE, write_traces

SAVE = "save_mixed_trace_depth_recipe"
READ = "inspect_saved_mixed_trace_depth_recipe"
INSPECT = "inspect_mixed_trace_engraving_depth_profile"
PROJECT = "recipe-source.cad.json"
RECIPE = "timber.mixed-depth-recipe.json"
ANCHORS = anchors((0, 0), (MID, 1.25), (1, 2))


def _bytes(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()


def _geom_digest(vertices):
    fields = [[float(n or 0).hex() for n in row] for row in vertices]
    return sha256(_bytes(dict(format="ordered-xy-bulge-binary64-v1", closed=False, vertices=fields))[:-1]).hexdigest()


async def exercise_mixed_depth_recipe(test, request, root):
    async def ok(method, **args):
        r = await request(method, **args)
        test.assertTrue(r["ok"], r)
        return r["result"]

    async def reject(method, error, **args):
        r = await request(method, **args)
        test.assertFalse(r["ok"], r)
        test.assertEqual(r["error"]["code"], error, r)
        test.assertNotIn("result", r)

    def numeric(profile):
        return {key: value for key, value in profile.items() if key not in ("document_id", "revision")}

    _write = root / SOURCE
    write_traces(_write)
    loaded = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    item, = (await ok("list_entities", layer="FORWARD", **guard(loaded)))["entities"]
    trace_id = item["id"]
    original = await ok("get_entity", document_id=loaded["document_id"], entity_id=trace_id)
    extra = (await ok("create_line", start_mm=[30, 30], end_mm=[35, 30], **guard(loaded)))["entity_id"]
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    first = await ok("get_document")
    selection = await ok("get_selection", document_id=first["document_id"])
    operations = await ok("cam_list", document_id=first["document_id"])
    base_files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, base_files)
    test.assertIn(SOURCE, base_files)

    common = dict(entity_id=trace_id, work_origin_mm=ORIGIN, anchors=ANCHORS)
    save = dict(**guard(first), **common, output_path=RECIPE)
    original_profile = await ok(INSPECT, **guard(first), **common, sample_fractions=[MID])
    receipt = await ok(SAVE, **save)
    test.assertEqual((receipt["entity_id"], receipt["schema_version"], receipt["anchor_count"],
                      receipt["filename"], receipt["units"], receipt["machine_acceptance"]),
                     (trace_id, 1, 3, RECIPE, "mm", "not_assessed"))
    data = (root / RECIPE).read_bytes()
    digest = sha256(data).hexdigest()
    fields = json.loads(data)
    test.assertEqual(receipt["bytes_written"], len(data))
    test.assertEqual(receipt["recipe_sha256"], digest)
    test.assertEqual(receipt["geometry_sha256"], _geom_digest(original["vertices"]))
    test.assertEqual(fields, dict(format="engraving-workbench-mixed-depth-recipe",
                                  scope="offline_mixed_trace_depth_recipe_only", schema_version=1, units="mm",
                                  entity_id=trace_id, geometry_sha256=receipt["geometry_sha256"],
                                  work_origin_mm=ORIGIN, anchors=ANCHORS))
    test.assertEqual(set(p.name for p in root.iterdir() if p.is_file()), set(base_files) | {RECIPE})
    test.assertEqual((await ok("get_document"), await ok("get_selection", document_id=first["document_id"]),
                      await ok("cam_list", document_id=first["document_id"])), (first, selection, operations))
    await reject(SAVE, "OUTPUT_EXISTS", **(save | {"anchors": anchors((0,0), (1,.9))}))
    test.assertEqual((root / RECIPE).read_bytes(), data)

    reopened = await ok("open_project", path=PROJECT, **guard(first))
    test.assertNotEqual(reopened["document_id"], first["document_id"])
    new_item, = (await ok("list_entities", layer="FORWARD", **guard(reopened)))["entities"]
    test.assertEqual(new_item["id"], trace_id)
    read = dict(**guard(reopened), path=RECIPE, expected_sha256=digest.upper(), sample_fractions=[MID])
    current = await ok(READ, **read)
    test.assertEqual(current["document_id"], reopened["document_id"])
    test.assertEqual(current["revision"], reopened["revision"])
    test.assertEqual(current["entity_id"], trace_id)
    test.assertEqual(current["recipe_sha256"], digest)
    test.assertIs(current["source_matches"], True)
    test.assertIs(current["expected_sha256_matched"], True)
    test.assertIsNone((await ok(READ, **(read | {"expected_sha256": None})))["expected_sha256_matched"])
    test.assertEqual(numeric(current["profile"]), numeric(original_profile))
    mid, = current["profile"]["samples"]
    test.assertAlmostEqual(current["profile"]["total_length_mm"], LENGTH, delta=1e-12)
    test.assertAlmostEqual(mid["distance_mm"], 10+5*pi/4, delta=1e-12)
    test.assertAlmostEqual(mid["depth_mm"], 1.25, delta=1e-12)
    test.assertLess(dist(mid["work_xy_mm"], (18-5/sqrt(2), 16-5/sqrt(2))), 1e-12)
    test.assertEqual([r["work_xy_mm"] for r in current["profile"]["source_vertices"][1:3]], [[13,16],[18,11]])
    await reject(READ, "STALE_DOCUMENT", **(read | guard(first)))
    await reject(READ, "DEPTH_RECIPE_SHA_MISMATCH", **(read | {"expected_sha256": "0"*64}))
    await reject(READ, "FILE_NOT_FOUND", **(read | {"path": "missing.mixed-depth-recipe.json"}))
    for bad_path in ("../"+RECIPE, "nested/"+RECIPE, "C:"+RECIPE, "\\share\\"+RECIPE, "CON"+RECIPE[6:]):
        await reject(SAVE, "PATH_OUTSIDE_WORKSPACE", **(save | guard(reopened) | {"output_path": bad_path}))
        await reject(READ, "PATH_OUTSIDE_WORKSPACE", **(read | {"path": bad_path}))
    await reject(SAVE, "INVALID_FILE", **(save | guard(reopened) | {"output_path": "bad.json"}))
    await reject(READ, "INVALID_FILE", **(read | {"path": ".mixed-depth-recipe.json"}))

    candidates = {
        "duplicate": (b'{"units":"mm",'+data[1:], "INVALID_DEPTH_RECIPE"),
        "extra": (_bytes(fields | {"output_path": "a.json"}), "INVALID_DEPTH_RECIPE"),
        "version": (_bytes(fields | {"schema_version": True}), "UNSUPPORTED_DEPTH_RECIPE_VERSION"),
        "bool-depth": (_bytes(fields | {"anchors": anchors((0,False), (1,2))}), "INVALID_DEPTH_RECIPE"),
        "nonfinite": (data.replace(b'"depth_mm":2.0', b'"depth_mm":Infinity'), "INVALID_DEPTH_RECIPE"),
        "underflow": (data.replace(b'"depth_mm":2.0', b'"depth_mm":1e-5000'), "INVALID_DEPTH_RECIPE"),
        "encoding": (b"\xff\xfe{}", "INVALID_DEPTH_RECIPE"),
        "oversize": (data+b" "*8192, "INVALID_FILE"),
        "wrong-id": (_bytes(fields | {"entity_id": "other"}), "DEPTH_RECIPE_SOURCE_MISMATCH"),
        "wrong-shape": (_bytes(fields | {"entity_id": extra}), "DEPTH_RECIPE_SOURCE_MISMATCH"),
    }
    for stem, (raw, code) in candidates.items():
        name = stem+".mixed-depth-recipe.json"
        test.assertNotEqual(raw, data)
        (root / name).write_bytes(raw)
        with test.subTest(stem=stem):
            await reject(READ, code, **(read | {"path": name, "expected_sha256": sha256(raw).hexdigest()}))
        test.assertEqual((root / name).read_bytes(), raw)

    # An exact-looking copy with the original ID and the same overall
    # bounds but a different bulge must not silently use the recipe.
    variant = json.loads(base_files[PROJECT])
    changed = next(row for row in variant["entities"] if row["id"] == trace_id)
    changed["vertices"][1][2] = .2
    path = "changed-bulge.cad.json"
    (root / path).write_bytes(_bytes(variant))
    original_bounds = await ok("measure_bounds", document_id=reopened["document_id"], entity_ids=[trace_id])
    other = await ok("open_project", path=path, **guard(reopened))
    altered_bounds = await ok("measure_bounds", document_id=other["document_id"], entity_ids=[trace_id])
    test.assertEqual(original_bounds["bounds"], altered_bounds["bounds"])
    await ok(INSPECT, **guard(other), **common)
    await reject(READ, "DEPTH_RECIPE_SOURCE_MISMATCH", **(read | guard(other)))
    reopened = await ok("open_project", path=PROJECT, **guard(other))

    await ok("move_entities", **guard(reopened), entity_ids=[extra], delta_mm=[2, 1])
    unrelated = await ok("get_document")
    result = await ok(READ, **(read | guard(unrelated)))
    test.assertEqual(numeric(result["profile"]), numeric(original_profile))
    await ok("move_entities", **guard(unrelated), entity_ids=[trace_id], delta_mm=[.25, 0])
    moved = await ok("get_document")
    await reject(READ, "DEPTH_RECIPE_SOURCE_MISMATCH", **(read | guard(moved)))
    test.assertEqual(await ok("get_document"), moved)
    test.assertEqual((root / RECIPE).read_bytes(), data)
    for name, content in base_files.items():
        test.assertEqual((root/name).read_bytes(), content)


class MixedDepthRecipeTests(unittest.TestCase):
    def test_roundtrip_via_strict_mcp(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok": True, "result": cmd.call_local(name, args, ws)}
                except WorkbenchError as e:
                    return error_reply(e.code, str(e))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_depth_recipe(self, request, root))

    def test_schema_does_not_accept_machine_or_stored_svg_fields(self):
        async def exercise():
            mcp = make_server(Path("."))
            definitions = {tool.name: tool.input_schema for tool in await mcp.list_tools()}
            strict = dict(document_id="doc", expected_revision=0)
            save = dict(**strict, entity_id="one", output_path=RECIPE, work_origin_mm=ORIGIN, anchors=ANCHORS)
            read = dict(**strict, path=RECIPE)
            for method, good, bad in ((SAVE, save, {"svg": "<svg/>"}), (SAVE, save, {"feed_rate": 100}),
                                      (SAVE, save, {"expected_revision": True}), (READ, read, {"entity_id": "one"}),
                                      (READ, read, {"expected_sha256": "ab"}), (READ, read, {"sample_fractions": [2]})):
                self.assertFalse(definitions[method]["additionalProperties"])
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(method, good | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_a_changed_recipe_during_replay_is_not_reported_as_matching(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd = Commands()
            write_traces(root / SOURCE)
            cmd.import_dxf(root / SOURCE, source_unit="mm", **cmd.guard())
            entity = cmd.list_entities(**cmd.guard(), layer="FORWARD")["entities"][0]["id"]
            cmd.call_local(SAVE, dict(**cmd.guard(), output_path=RECIPE, entity_id=entity,
                                      work_origin_mm=ORIGIN, anchors=ANCHORS), root)
            before = cmd.get_document()
            original = cmd.inspect_mixed_trace_engraving_depth_profile

            def changed(**args):
                path = root / RECIPE
                path.write_bytes(path.read_bytes() + b" ")
                return original(**args)

            with patch.object(cmd, "inspect_mixed_trace_engraving_depth_profile", side_effect=changed):
                with self.assertRaises(WorkbenchError) as ctx:
                    cmd.call_local(READ, dict(**cmd.guard(), path=RECIPE), root)
            self.assertEqual(ctx.exception.code, "DEPTH_RECIPE_FILE_CHANGED")
            self.assertEqual(cmd.get_document(), before)
