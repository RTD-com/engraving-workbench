"""Read-only dual-source checks, exercised through MCP and Windows desktop."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import paired_plaque_setup as setup, paired_plaque_verify as verify
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12, setup_jobs
from test_paired_plaque_check import CHECK, TOOL as SAVE_CHECK, read_check
from test_paired_plaque_setup import RECIPE, SAVE as SAVE_RECIPE, READ as READ_RECIPE

TOOL = "verify_saved_paired_plaque_check"


def digest(raw):
    return sha256(raw).hexdigest()


async def exercise_paired_plaque_verify(test, request, root):
    async def ok(method, **args):
        result = await request(method, **args)
        test.assertTrue(result["ok"], result)
        return result["result"]

    async def reject(code, args, *location):
        result = await request(TOOL, **args)
        test.assertFalse(result["ok"], result)
        test.assertNotIn("result", result)
        test.assertEqual(result["error"]["code"], code, result)
        for term in location:
            test.assertIn(term, result["error"]["message"])

    async def state():
        doc = await ok("get_document")
        q = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **q), await ok("cam_list", **q)

    initial = {f.name for f in root.iterdir()}
    independently_write_r12(root / DXF, second_line_y=0)
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True, **guard((await state())[0]))
    old = guard((await state())[0])
    await ok("save_project_as", path=PROJECT, **old)
    jobs = setup_jobs()
    original = await ok(SAVE_RECIPE, jobs=jobs, output_path=RECIPE, **old)
    original_sha = original["recipe_sha256"]
    receipt = await ok(SAVE_CHECK, path=RECIPE, expected_sha256=original_sha, output_path=CHECK, **old)
    truth = read_check(test, root, CHECK, receipt, original_sha, "AB")

    alternate_recipe = "other.paired-plaque-setup.json"
    alternate_check = "other.paired-plaque-check.json"
    changed_jobs = deepcopy(jobs)
    changed_jobs[1]["profile"]["max_stepdown_mm"] = .9
    alternate = await ok(SAVE_RECIPE, jobs=changed_jobs, output_path=alternate_recipe, **old)
    other_sha = alternate["recipe_sha256"]
    other_artifact = await ok(SAVE_CHECK, path=alternate_recipe, expected_sha256=other_sha,
                              output_path=alternate_check, **old)
    other = read_check(test, root, alternate_check, other_artifact, other_sha, "AB", (-.9,-1.8,-2.25))
    test.assertEqual(truth["jobs"][1]["stages"][1]["levels"][-1], other["jobs"][1]["stages"][1]["levels"][-1])

    contents = {name: (root / name).read_bytes() for name in (DXF, PROJECT, RECIPE, CHECK, alternate_recipe, alternate_check)}
    fresh = await ok("open_project", path=PROJECT, **old)
    g = guard(fresh)
    before = await state()
    params = dict(path=CHECK, expected_sha256=digest(contents[CHECK]), recipe_path=RECIPE,
                  expected_recipe_sha256=digest(contents[RECIPE]), **g)
    expected = {
        "document_id": g["document_id"], "revision": g["expected_revision"],
        "scope": "offline_paired_plaque_acceptance_verification_only", "schema_version": 1, "units": "mm",
        "check_sha256": receipt["sha256"], "recipe_sha256": original_sha, "matches": True,
        "cross_piece_transitions": "not_generated", "machine_acceptance": "not_assessed",
        "jobs": [{"label": f"{prefix} 木牌", "stages": [
            {"kind":"engraving_line_and_semicircle", "checked_level_count":1},
            {"kind":"holes_and_outer_profile", "checked_level_count":3},
        ]} for prefix in ("A","B")],
    }
    test.assertEqual(await ok(TOOL, **params), expected)
    await reject("STALE_DOCUMENT", params | old)
    await reject("PAIRED_CHECK_SHA_MISMATCH", params | {"expected_sha256":"0"*64})
    await reject("PAIRED_SETUP_SHA_MISMATCH", params | {"expected_recipe_sha256":"0"*64})
    await reject("PATH_OUTSIDE_WORKSPACE", params | {"path":"../"+CHECK})
    await reject("PATH_OUTSIDE_WORKSPACE", params | {"recipe_path":"sub/"+RECIPE})
    await reject("PAIRED_CHECK_MISMATCH",
                 params | {"path":alternate_check, "expected_sha256":other_artifact["sha256"]}, "recipe_sha256")
    passed_other = await ok(TOOL, **(params | {"path":alternate_check, "expected_sha256":other_artifact["sha256"],
                                            "recipe_path":alternate_recipe, "expected_recipe_sha256":other_sha}))
    test.assertEqual(passed_other, expected | {"check_sha256":other_artifact["sha256"], "recipe_sha256":other_sha})

    # Independently serialize deliberately changed reports, with a correct
    # digest for each set of bytes. Digest-only verification cannot pass them.
    specimen = "independent.paired-plaque-check.json"

    def independent(data):
        raw = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
        (root / specimen).write_bytes(raw)
        return params | {"path":specimen, "expected_sha256":digest(raw)}

    p = independent(truth)
    test.assertNotEqual(p["expected_sha256"], params["expected_sha256"])
    test.assertEqual(await ok(TOOL, **p), expected | {"check_sha256":p["expected_sha256"]})
    await reject("PAIRED_CHECK_MISMATCH", independent(other | {"recipe_sha256":original_sha}),
                 "工件 2「B 木牌」", "holes_and_outer_profile", "第 1 层", "z_mm")
    mutated = deepcopy(truth)
    b_marks, b_profile = mutated["jobs"][1]["stages"]
    b_marks["levels"][0]["centerline_bounds_mm"][3] = 6
    await reject("PAIRED_CHECK_MISMATCH", independent(mutated),
                 "工件 2「B 木牌」", "第 1 层", "centerline_bounds_mm", "10")
    b_marks["levels"][0]["centerline_bounds_mm"][3] = 10
    b_profile["levels"][1]["cut_path_count"] = 2
    await reject("PAIRED_CHECK_MISMATCH", independent(mutated), "第 2 层", "cut_path_count")
    b_profile["levels"][1]["cut_path_count"] = 3
    b_profile["levels"].pop()
    await reject("PAIRED_CHECK_MISMATCH", independent(mutated), "工件 2", "第 3 层", "缺少")
    await reject("PAIRED_CHECK_MISMATCH", independent(truth | {"jobs":truth["jobs"][::-1]}), "工件 1", "label")

    for field, change in (("role_layers", {"outline":"B_Body", "holes":"A_Holes", "line":"B_Stroke", "arc":"B_HalfArc"}),
                          ("work_origin_mm", [165,-2]), ("stock_bounds_mm", [-5,-5,69,25])):
        item = truth["jobs"][1] | {field:change}
        await reject("PAIRED_CHECK_MISMATCH", independent(truth | {"jobs":[truth["jobs"][0],item]}), "工件 2", field)
    mutated = deepcopy(truth)
    mutated["jobs"][1]["stages"][1]["tool_diameter_mm"] = 5
    await reject("PAIRED_CHECK_MISMATCH", independent(mutated), "工件 2", "阶段 2", "tool_diameter_mm")
    await reject("INVALID_PAIRED_CHECK", independent(truth | {"motion_sequence":[]}), "未知字段")
    await reject("UNSUPPORTED_PAIRED_CHECK_VERSION", independent(truth | {"schema_version":2}), "版本 1")
    (root / specimen).unlink()
    test.assertEqual(await state(), before)

    current = await ok(READ_RECIPE, path=RECIPE, expected_sha256=original_sha, **g)
    b_line, = current["preview"]["jobs"][1]["preview"]["roles"]["line"]["entities"]
    await ok("move_entities", entity_ids=[b_line["entity_id"]], delta_mm=[0,10], **g)
    state_changed = await state()
    await reject("PAIRED_SETUP_SOURCE_MISMATCH", params | guard(state_changed[0]), "B 木牌")
    test.assertEqual(await state(), state_changed)
    test.assertEqual({f.name for f in root.iterdir()}, initial | contents.keys())
    for name, raw in contents.items():
        test.assertEqual((root / name).read_bytes(), raw)


class PairedPlaqueVerifyTests(unittest.TestCase):
    def test_known_sha_wrong_first_layer_and_exact_arc_bounds_are_located(self):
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
                asyncio.run(exercise_paired_plaque_verify(self, request, root))

    def prepare(self, root):
        cmd = Commands()
        independently_write_r12(root / DXF, second_line_y=0)
        cmd.import_dxf(root / DXF, source_unit="mm", preserve_layer_state=True, **cmd.guard())
        cmd.save_project_as(root / PROJECT, **cmd.guard())
        job = cmd.save_paired_plaque_setup(workspace=root, output_path=RECIPE, jobs=setup_jobs(), **cmd.guard())
        archive = cmd.save_paired_plaque_check(workspace=root, path=RECIPE, expected_sha256=job["recipe_sha256"],
                                               output_path=CHECK, **cmd.guard())
        return cmd, dict(workspace=root, path=CHECK, expected_sha256=archive["sha256"], recipe_path=RECIPE,
                         expected_recipe_sha256=job["recipe_sha256"], **cmd.guard())

    def test_decimal_rounding_duplicate_keys_links_and_bounded_file(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd, args = self.prepare(root)
            path = root / CHECK
            original = path.read_bytes()
            before = cmd.get_document()
            all_input = {f: f.read_bytes() for f in root.iterdir()}
            for old, new, code in (
                (b'"z_mm":-0.75', b'"z_mm":-0.75000000000000001', "PAIRED_CHECK_MISMATCH"),
                (b'"z_mm":-0.75', b'"z_mm":NaN', "INVALID_PAIRED_CHECK"),
                (b'"z_mm":-0.75', b'"z_mm":-0.75,"z_mm":-0.75', "INVALID_PAIRED_CHECK"),
                (b'"cut_path_count":3', b'"cut_path_count":true', "INVALID_PAIRED_CHECK"),
                (b'"cut_path_count":3', b'"cut_path_count":3.0', "INVALID_PAIRED_CHECK"),
                (b'"z_mm":-0.75', b'"z_mm":"' + b"x"*65536 + b'"', "INVALID_FILE"),
            ):
                raw = original.replace(old, new, 1)
                self.assertNotEqual(raw, original)
                path.write_bytes(raw)
                with self.subTest(code=code, value=new[:40]), self.assertRaises(WorkbenchError) as err:
                    cmd.verify_saved_paired_plaque_check(**(args | {"expected_sha256":digest(raw)}))
                self.assertEqual(err.exception.code, code)
                self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(original)
            link = root / ("alias." + CHECK)
            try:
                link.symlink_to(path)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(WorkbenchError) as err:
                    cmd.verify_saved_paired_plaque_check(**(args | {"path":link.name}))
                self.assertEqual(err.exception.code, "INVALID_FILE")
                link.unlink()
            self.assertEqual(cmd.get_document(), before)
            self.assertEqual({f: f.read_bytes() for f in root.iterdir()}, all_input)

    def test_both_snapshots_and_the_project_are_rechecked_before_success(self):
        for change, code in (("check replaced", "PAIRED_CHECK_FILE_CHANGED"), ("recipe edited", "PAIRED_SETUP_FILE_CHANGED"),
                             ("drawing changed", "STALE_DOCUMENT"), ("save as", "PAIRED_SETUP_SOURCE_MISMATCH")):
            with self.subTest(change=change), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cmd, args = self.prepare(root)
                originals = {f: f.read_bytes() for f in root.iterdir()}
                expected = set(originals)
                touched = []
                if change == "check replaced":
                    # Replace the filename even with identical bytes, after
                    # the second (recipe) snapshot has been revalidated.
                    finish = setup.finish_read

                    def mutate(workspace, snapshot):
                        finish(workspace, snapshot)
                        displaced = root / "displaced.json"
                        (root / CHECK).rename(displaced)
                        (root / CHECK).write_bytes(originals[root / CHECK])
                        expected.add(displaced)
                        touched.append(change)
                    target = "engraving.paired_plaque_setup.finish_read"
                else:
                    compare = verify.verify_check

                    def mutate(*args2):
                        outcome = compare(*args2)
                        if change == "recipe edited":
                            originals[root / RECIPE] += b" "
                            (root / RECIPE).write_bytes(originals[root / RECIPE])
                        elif change == "drawing changed":
                            cmd.move_entities([cmd.document.drawing.entities[0].id], [1,0], **cmd.guard())
                        else:
                            cmd.save_project_as(root / "renamed.cad.json", **cmd.guard())
                            expected.add(root / "renamed.cad.json")
                        touched.append(change)
                        return outcome
                    target = "engraving.paired_plaque_verify.verify_check"
                with patch(target, side_effect=mutate), self.assertRaises(WorkbenchError) as error:
                    cmd.verify_saved_paired_plaque_check(**args)
                self.assertEqual(error.exception.code, code)
                self.assertEqual(touched, [change])
                self.assertEqual(set(root.iterdir()), expected)
                for f, raw in originals.items():
                    self.assertEqual(f.read_bytes(), raw)

    def test_final_archive_check_cannot_hide_save_as_or_recipe_change(self):
        for change, code in (("save as", "PAIRED_SETUP_SOURCE_MISMATCH"),
                             ("recipe", "PAIRED_SETUP_FILE_CHANGED")):
            with self.subTest(change=change), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cmd, args = self.prepare(root)
                expected = {p: p.read_bytes() for p in root.iterdir()}
                finish = verify.finish_check
                guard = cmd.guard()

                def mutate(workspace, snapshot):
                    finish(workspace, snapshot)
                    if change == "save as":
                        new = root / "new.cad.json"
                        cmd.save_project_as(new, **guard)
                        expected[new] = new.read_bytes()
                    else:
                        expected[root / RECIPE] += b" "
                        (root / RECIPE).write_bytes(expected[root / RECIPE])

                with patch.object(verify, "finish_check", side_effect=mutate), self.assertRaises(WorkbenchError) as err:
                    cmd.verify_saved_paired_plaque_check(**args)
                self.assertEqual(err.exception.code, code)
                self.assertEqual(cmd.guard(), guard)  # Neither change advances the revision.
                self.assertEqual({p: p.read_bytes() for p in root.iterdir()}, expected)

    def test_strict_input_requires_two_trusted_digests_and_forbids_outputs(self):
        async def attempt():
            server = make_server(Path("."))
            args = dict(path=CHECK, expected_sha256="a"*64, recipe_path=RECIPE,
                        expected_recipe_sha256="b"*64, **Commands().guard())
            for bad in (
                args | {"expected_revision":True}, args | {"expected_revision":-1},
                args | {"expected_sha256":"bad"}, args | {"expected_recipe_sha256":"bad"},
                args | {"output_path":CHECK}, args | {"force":True},
                {key: value for key, value in args.items() if key != "expected_recipe_sha256"},
            ):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(attempt())
            wire.assert_not_called()
