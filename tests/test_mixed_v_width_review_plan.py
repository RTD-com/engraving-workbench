"""Offline batch standards round-trip; no machine programs or private fixtures."""

import asyncio
from hashlib import sha256
import json
from math import sqrt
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
from test_mixed_depth_recipe import _bytes, _geom_digest
from test_mixed_trace_depth_profile import ORIGIN
from test_mixed_v_groove_width import CONE
from test_mixed_v_groove_width_batch import FLAT, LAYERS, PEAK, TOOL, write_fixture
from test_mixed_v_groove_width_span import SPAN


SAVE = "save_mixed_trace_v_groove_width_plan"
READ = "inspect_saved_mixed_trace_v_groove_width_plan"
SUFFIX = ".v-width-review-plan.json"
PLAN = "wood-review" + SUFFIX
SOURCE = "width-plan-traces.dxf"
PROJECT = "width-plan.cad.json"
SCOPE = "offline_independent_mixed_trace_v_width_review_plan_only"


def _cases(ids):
    return [dict(entity_id=ids[0], anchors=FLAT, span=SPAN), dict(entity_id=ids[1], anchors=PEAK, span=SPAN)]


def _compare_batch(result):
    return {**{k: v for k, v in result.items() if k not in ("document_id", "revision", "cases")},
            "cases": [{**row, "report": {k: v for k, v in row["report"].items()
                                         if k not in ("document_id", "revision")}} for row in result["cases"]]}


async def exercise_mixed_v_width_review_plan(test, request, root):
    async def ok(method, **args):
        r = await request(method, **args)
        test.assertTrue(r["ok"], r)
        return r["result"]

    async def reject(method, expected, index=None, **args):
        r = await request(method, **args)
        test.assertFalse(r["ok"], r)
        test.assertEqual(r["error"]["code"], expected, r)
        test.assertNotIn("result", r)
        if index is not None:
            test.assertIn(f"第 {index} 条线稿", r["error"]["message"])

    async def ids_for(doc):
        ids = []
        for layer in LAYERS[:2]:
            row, = (await ok("list_entities", layer=layer, **guard(doc)))["entities"]
            ids.append(row["id"])
        return ids

    async def state():
        doc = await ok("get_document")
        current = dict(document_id=doc["document_id"])
        return (doc, await ok("get_selection", **current), await ok("cam_list", **current))

    def files():
        return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}

    write_fixture(root / SOURCE)
    initial = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = await ids_for(initial)
    extra = (await ok("create_line", start_mm=[0,25], end_mm=[5,25], **guard(initial)))["entity_id"]
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await state()
    base_files = files()
    params = dict(**guard(before[0]), work_origin_mm=ORIGIN, cone=CONE, cases=_cases(ids))
    original = await ok(TOOL, **params)
    test.assertEqual(original["decision"], "outside")
    await reject(SAVE, "UNKNOWN_ENTITY", index=2, output_path="bad"+SUFFIX,
                 **(params | {"cases": [params["cases"][0], params["cases"][1] | {"entity_id":"missing"}]}))
    test.assertEqual(files(), base_files)
    receipt = await ok(SAVE, output_path=PLAN, **params)
    raw = (root / PLAN).read_bytes()
    digest = sha256(raw).hexdigest()
    test.assertEqual((receipt["scope"], receipt["schema_version"], receipt["filename"], receipt["units"],
                      receipt["case_count"], receipt["bytes_written"], receipt["plan_sha256"],
                      receipt["machine_acceptance"]), (SCOPE, 1, PLAN, "mm", 2, len(raw), digest, "not_assessed"))
    payload = json.loads(raw)
    expected = []
    for row in params["cases"]:
        entity = await ok("get_entity", document_id=initial["document_id"], entity_id=row["entity_id"])
        expected.append(row | {"geometry_sha256": _geom_digest(entity["vertices"])})
    test.assertEqual(payload, dict(format="engraving-workbench-v-width-review-plan", scope=SCOPE,
                                   schema_version=1, units="mm", work_origin_mm=ORIGIN, cone=CONE, cases=expected))
    test.assertEqual(files(), base_files | {PLAN: raw})
    test.assertEqual(await state(), before)
    await reject(SAVE, "OUTPUT_EXISTS", output_path=PLAN, **params)
    for name in ("../"+PLAN, "nested/"+PLAN, "C:"+PLAN, "CON"+SUFFIX):
        await reject(SAVE, "PATH_OUTSIDE_WORKSPACE", output_path=name, **params)
        await reject(READ, "PATH_OUTSIDE_WORKSPACE", path=name, **guard(before[0]))
    await reject(SAVE, "INVALID_FILE", output_path="not-a-plan.json", **params)

    reopened = await ok("open_project", path=PROJECT, **guard(before[0]))
    test.assertNotEqual(reopened["document_id"], before[0]["document_id"])
    test.assertEqual(await ids_for(reopened), ids)
    reopened_state = await state()
    read = dict(**guard(reopened), path=PLAN, expected_sha256=digest.upper())
    verified = await ok(READ, **read)
    test.assertEqual((verified["document_id"], verified["revision"], verified["scope"], verified["plan_sha256"],
                      verified["expected_sha256_matched"], verified["source_matches"]),
                     (reopened["document_id"], reopened["revision"], SCOPE, digest, True, True))
    test.assertEqual(verified["source_bindings"], [{k: row[k] for k in ("entity_id","geometry_sha256")}
                                                  for row in expected])
    test.assertEqual(verified["batch"], await ok(TOOL, **(params | guard(reopened))))
    test.assertEqual(_compare_batch(verified["batch"]), _compare_batch(original))
    test.assertEqual(verified["batch"]["case_counts"], {"within":1, "outside":1, "numeric_boundary":0})
    test.assertAlmostEqual(verified["batch"]["cases"][1]["report"]["largest_error"]["signed_width_error_mm"],
                           .5/sqrt(3), delta=1e-14)
    test.assertIsNone((await ok(READ, **(read | {"expected_sha256":None})))["expected_sha256_matched"])
    test.assertEqual(await state(), reopened_state)
    test.assertEqual(files(), base_files | {PLAN:raw})
    await reject(READ, "STALE_DOCUMENT", **(read | guard(before[0])))
    await reject(READ, "V_WIDTH_REVIEW_PLAN_SHA_MISMATCH", **(read | {"expected_sha256":"0"*64}))
    await reject(READ, "FILE_NOT_FOUND", **(read | {"path":"missing"+SUFFIX}))

    first, second = payload["cases"]
    candidates = {
        "duplicate-key": (b'{"units":"mm",'+raw[1:], "INVALID_V_WIDTH_REVIEW_PLAN", None),
        "bad-nested-keys": (_bytes(payload | {"cases":[first, second | {"result":"within"}]}),
                            "INVALID_V_WIDTH_REVIEW_PLAN", 2),
        "nonfinite": (raw.replace(b'"depth_mm":1.25', b'"depth_mm":NaN'), "INVALID_V_WIDTH_REVIEW_PLAN", None),
        "underflow": (raw.replace(b'"depth_mm":1.25', b'"depth_mm":1e-5000'), "INVALID_V_WIDTH_REVIEW_PLAN", 2),
        "wrong-units": (_bytes(payload | {"units":"inch"}), "INVALID_V_WIDTH_REVIEW_PLAN", None),
        "bad-version": (_bytes(payload | {"schema_version":True}), "UNSUPPORTED_V_WIDTH_REVIEW_PLAN_VERSION", None),
        "oversize": (raw+b" "*32768, "INVALID_FILE", None),
        "malformed-utf8": (b"\xff\xfe{}", "INVALID_V_WIDTH_REVIEW_PLAN", None),
        "missing-id": (_bytes(payload | {"cases":[first, second | {"entity_id":"absent"}]}),
                       "V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH", 2),
        "wrong-geometry-hash": (_bytes(payload | {"cases":[first, second | {"geometry_sha256":"0"*64}]}),
                                 "V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH", 2),
        "duplicate-id": (_bytes(payload | {"cases":[first, second | {"entity_id":ids[0]}]}),
                         "INVALID_V_WIDTH_REVIEW_PLAN", 2),
        "outside-numeric-range": (_bytes(payload | {"cases":[first, second | {"span":SPAN | {"tolerance_mm":-1}}]}),
                                  "INVALID_ARGUMENT", 2),
    }
    for stem, (bad, code, index) in candidates.items():
        test.assertNotEqual(bad, raw)
        name = stem + SUFFIX
        (root / name).write_bytes(bad)
        with test.subTest(stem=stem):
            await reject(READ, code, index=index, **(read | {"path":name, "expected_sha256":sha256(bad).hexdigest()}))
        test.assertEqual((root / name).read_bytes(), bad)
    test.assertEqual(await state(), reopened_state)

    # Same extents and original IDs are not enough when the original true arc changes.
    variant = json.loads(base_files[PROJECT])
    changed = next(row for row in variant["entities"] if row["id"] == ids[1])
    changed["vertices"][1][2] = -.2
    changed_name = "changed-width-arc.cad.json"
    (root / changed_name).write_bytes(_bytes(variant))
    bounds = await ok("measure_bounds", document_id=reopened["document_id"], entity_ids=[ids[1]])
    altered = await ok("open_project", path=changed_name, **guard(reopened))
    test.assertEqual((await ok("measure_bounds", document_id=altered["document_id"], entity_ids=[ids[1]]))["bounds"],
                     bounds["bounds"])
    await ok(TOOL, **(params | guard(altered)))
    await reject(READ, "V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH", index=2, **(read | guard(altered)))

    reopened = await ok("open_project", path=PROJECT, **guard(altered))
    await ok("move_entities", **guard(reopened), entity_ids=[extra], delta_mm=[2,1])
    unrelated = await state()
    await reject(READ, "STALE_DOCUMENT", **(read | guard(reopened)))
    verified = await ok(READ, **(read | guard(unrelated[0])))
    test.assertEqual(_compare_batch(verified["batch"]), _compare_batch(original))
    test.assertEqual(await state(), unrelated)
    for name, content in (base_files | {PLAN:raw}).items():
        test.assertEqual((root / name).read_bytes(), content)


class MixedVWidthReviewPlanTests(unittest.TestCase):
    def test_roundtrip_via_strict_mcp(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok":True, "result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await server.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_mixed_v_width_review_plan(self,request,root))

    def test_strict_schema_keeps_write_and_read_separate(self):
        async def exercise():
            server = make_server(Path("."))
            definitions = {tool.name:tool.input_schema for tool in await server.list_tools()}
            common = dict(document_id="doc",expected_revision=0)
            save = dict(**common,output_path=PLAN,work_origin_mm=ORIGIN,cone=CONE,cases=_cases(["first","second"]))
            read = dict(**common,path=PLAN)
            for method, good, bad in (
                (SAVE, save, {"expected_sha256":"0"*64}),
                (SAVE, save, {"overwrite":True}),
                (SAVE, save, {"cone":CONE | {"feed":100}}),
                (SAVE, save, {"cases":[save["cases"][0] | {"geometry_sha256":"0"*64}]}),
                (READ, read, {"cases":save["cases"]}),
                (READ, read, {"output_path":PLAN}),
                (READ, read, {"expected_sha256":"ab"}),
                (READ, read, {"expected_revision":False}),
            ):
                self.assertFalse(definitions[method]["additionalProperties"])
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(method,good | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_late_binding_failure_precedes_any_recheck_and_links_refused(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, args = self._loaded(root)
            cmd.call_local(SAVE, args, root)
            raw = (root / PLAN).read_bytes()
            payload = json.loads(raw)
            payload["cases"][1]["entity_id"] = "absent"
            bad = root / ("changed"+SUFFIX)
            bad.write_bytes(_bytes(payload))
            with patch.object(cmd, "check_mixed_trace_v_groove_width_batch") as run:
                with self.assertRaises(WorkbenchError) as ctx:
                    cmd.call_local(READ, dict(**cmd.guard(),path=bad.name), root)
                self.assertEqual(ctx.exception.code, "V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH")
                self.assertIn("第 2 条线稿", str(ctx.exception))
                run.assert_not_called()
            link = root / ("link"+SUFFIX)
            link.hardlink_to(root / PLAN)
            for method, request in ((READ, dict(**cmd.guard(), path=link.name)),
                                    (SAVE, args | {"output_path":link.name})):
                with self.subTest(method=method), self.assertRaises(WorkbenchError) as ctx:
                    cmd.call_local(method, request, root)
                self.assertEqual(ctx.exception.code, "INVALID_FILE")
            self.assertEqual((root / PLAN).read_bytes(), raw)
            self.assertEqual(link.read_bytes(), raw)

    def test_modified_file_after_calculation_never_returns_a_result(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, args = self._loaded(root)
            cmd.call_local(SAVE, args, root)
            state = cmd.get_document()
            original = cmd.check_mixed_trace_v_groove_width_batch

            def changed(**params):
                result = original(**params)
                path = root / PLAN
                path.write_bytes(path.read_bytes() + b" ")
                return result

            with patch.object(cmd, "check_mixed_trace_v_groove_width_batch", side_effect=changed):
                with self.assertRaises(WorkbenchError) as ctx:
                    cmd.call_local(READ, dict(**cmd.guard(),path=PLAN), root)
            self.assertEqual(ctx.exception.code, "V_WIDTH_REVIEW_PLAN_FILE_CHANGED")
            self.assertEqual(cmd.get_document(), state)

    @staticmethod
    def _loaded(root):
        cmd = Commands()
        write_fixture(root / SOURCE)
        cmd.import_dxf(root / SOURCE, source_unit="mm", **cmd.guard())
        ids = [cmd.list_entities(**cmd.guard(), layer=layer)["entities"][0]["id"] for layer in LAYERS[:2]]
        return cmd, dict(**cmd.guard(), output_path=PLAN, work_origin_mm=ORIGIN, cone=CONE, cases=_cases(ids))
