"""Read the archived JSON back independently; no motion data belongs in it."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.storage import _atomic_write
from test_ai_2d_roundtrip import guard
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12, setup_jobs
from test_paired_plaque_setup import RECIPE, SAVE, READ

TOOL = "save_paired_plaque_check"
CHECK = "确认.paired-plaque-check.json"
SCOPE = "offline_paired_plaque_acceptance_summary_only"


def read_check(test, root, name, receipt, recipe_sha, order, b_steps=(-.75,-1.5,-2.25)):
    raw = (root / name).read_bytes()
    test.assertEqual(receipt, {
        "filename": name, "bytes_written": len(raw), "sha256": sha256(raw).hexdigest(),
        "recipe_sha256": recipe_sha, "scope": SCOPE, "schema_version": 1,
        "units": "mm", "job_count": 2, "machine_acceptance": "not_assessed",
    })
    data = json.loads(raw.decode("utf-8"))
    test.assertEqual({k: v for k, v in data.items() if k != "jobs"}, {
        "format": "engraving-workbench-paired-plaque-check", "scope": SCOPE, "schema_version": 1,
        "units": "mm", "recipe_sha256": recipe_sha, "machine_acceptance": "not_assessed",
        "cross_piece_transitions": "not_generated",
    })
    test.assertEqual([job["label"] for job in data["jobs"]], [f"{p} 木牌" for p in order])
    truths = {
        "A": ([10,-5], [-5,-5,65,25], [24,8,36,15], [-2,-2,62,22], -.5, (-1,-2,-2.5)),
        # Independent R12: B's line is at y=0, so its highest mark is
        # the R4 arc apex (3+4)-(-3)=10, not either endpoint at y=6.
        "B": ([165,-3], [-5,-5,70,25], [29,3,41,10], [3,-4,67,20], -.25, b_steps),
    }
    for prefix, job in zip(order, data["jobs"], strict=True):
        origin, stock, mark_box, profile_box, mark_z, profile_z = truths[prefix]
        test.assertEqual(set(job), {"label", "role_layers", "work_origin_mm", "stock_bounds_mm", "stages"})
        test.assertEqual((job["work_origin_mm"], job["stock_bounds_mm"]), (origin, stock))
        test.assertEqual(job["role_layers"], {"outline":f"{prefix}_Body", "holes":f"{prefix}_Holes",
                                              "line":f"{prefix}_Stroke", "arc":f"{prefix}_HalfArc"})
        for stage, (kind, diameter, depths, count, box) in zip(job["stages"], (
            ("engraving_line_and_semicircle", 2, [mark_z], 2, mark_box),
            ("holes_and_outer_profile", 4, profile_z, 3, profile_box),
        ), strict=True):
            test.assertEqual(set(stage), {"kind", "tool_diameter_mm", "levels"})
            test.assertEqual((stage["kind"], stage["tool_diameter_mm"]), (kind, diameter))
            test.assertEqual([level["z_mm"] for level in stage["levels"]], list(depths))
            for level in stage["levels"]:
                test.assertEqual(set(level), {"z_mm", "cut_path_count", "centerline_bounds_mm"})
                test.assertEqual(level["cut_path_count"], count)
                for actual, expected in zip(level["centerline_bounds_mm"], box, strict=True):
                    test.assertAlmostEqual(actual, expected, places=10)
    return data


async def exercise_paired_plaque_check(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        return reply["error"]["message"]

    async def state():
        doc = await ok("get_document")
        query = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **query), await ok("cam_list", **query)

    existing = {p.name for p in root.iterdir()}
    independently_write_r12(root / DXF, second_line_y=0)
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True, **guard((await state())[0]))
    initial_guard = guard((await state())[0])
    await ok("save_project_as", path=PROJECT, **initial_guard)
    a = setup_jobs()
    changed = deepcopy(a[::-1])
    changed[0]["profile"]["max_stepdown_mm"] = .9
    reversed_recipe = "reverse.paired-plaque-setup.json"
    p = await ok(SAVE, output_path=RECIPE, jobs=a, **initial_guard)
    rev = await ok(SAVE, output_path=reversed_recipe, jobs=changed, **initial_guard)
    original = {name: (root / name).read_bytes() for name in (DXF, PROJECT, RECIPE, reversed_recipe)}
    fresh = await ok("open_project", path=PROJECT, **initial_guard)
    before = await state()
    g = guard(fresh)
    args = dict(path=RECIPE, expected_sha256=p["recipe_sha256"], output_path=CHECK, **g)
    failed = "not-created.paired-plaque-check.json"
    await reject("PAIRED_SETUP_SHA_MISMATCH", args | {"expected_sha256":rev["recipe_sha256"]})
    await reject("STALE_DOCUMENT", args | initial_guard)
    for name in ("../" + CHECK, "sub/" + CHECK, "C:" + CHECK):
        await reject("PATH_OUTSIDE_WORKSPACE", args | {"output_path":name})
    await reject("INVALID_FILE", args | {"output_path":"output.json"})
    test.assertEqual({p.name for p in root.iterdir()}, existing | original.keys())

    receipt = await ok(TOOL, **args)
    baseline = read_check(test, root, CHECK, receipt, p["recipe_sha256"], "AB")
    saved = (root / CHECK).read_bytes()
    await reject("OUTPUT_EXISTS", args)
    # Same input is byte-for-byte deterministic across new output names.
    duplicate = "same.paired-plaque-check.json"
    same = await ok(TOOL, **(args | {"output_path":duplicate}))
    test.assertEqual((same["sha256"], (root / duplicate).read_bytes()), (receipt["sha256"], saved))
    out = "reverse.paired-plaque-check.json"
    alt = await ok(TOOL, **(args | {"path":reversed_recipe, "expected_sha256":rev["recipe_sha256"], "output_path":out}))
    reversed_data = read_check(test, root, out, alt, rev["recipe_sha256"], "BA", (-.9,-1.8,-2.25))
    test.assertEqual(baseline["jobs"][0], reversed_data["jobs"][1])
    b_old, b_new = (x["stages"][1]["levels"] for x in (baseline["jobs"][1], reversed_data["jobs"][0]))
    test.assertEqual(b_old[-1], b_new[-1])
    test.assertNotEqual(b_old[0]["z_mm"], b_new[0]["z_mm"])
    test.assertEqual(await state(), before)

    preview = await ok(READ, **g, path=RECIPE, expected_sha256=p["recipe_sha256"])
    line, = preview["preview"]["jobs"][1]["preview"]["roles"]["line"]["entities"]
    await ok("move_entities", entity_ids=[line["entity_id"]], delta_mm=[0,10], **g)
    modified = await state()
    message = await reject("PAIRED_SETUP_SOURCE_MISMATCH", args | guard(modified[0]) | {"output_path":failed})
    test.assertIn("B 木牌", message)
    test.assertEqual(await state(), modified)
    test.assertEqual({f.name for f in root.iterdir()}, existing | original.keys() | {CHECK, duplicate, out})
    test.assertEqual((root / CHECK).read_bytes(), saved)
    for name, raw in original.items():
        test.assertEqual((root / name).read_bytes(), raw)


class PairedPlaqueCheckTests(unittest.TestCase):
    def test_archive_all_levels_independent_bounds_and_same_terminal_depth(self):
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
                asyncio.run(exercise_paired_plaque_check(self, request, root))

    def prepare(self, root):
        cmd = Commands()
        independently_write_r12(root / DXF, second_line_y=0)
        cmd.import_dxf(root / DXF, source_unit="mm", preserve_layer_state=True, **cmd.guard())
        cmd.save_project_as(root / PROJECT, **cmd.guard())
        p = cmd.save_paired_plaque_setup(workspace=root, output_path=RECIPE, jobs=setup_jobs(), **cmd.guard())
        args = dict(workspace=root, path=RECIPE, expected_sha256=p["recipe_sha256"], output_path=CHECK, **cmd.guard())
        return cmd, args

    def test_max_bytes_exact_link_rejection_and_temporary_readback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd, args = self.prepare(root)
            before = cmd.get_document()
            originals = {f: f.read_bytes() for f in root.iterdir()}
            target = root / CHECK
            cmd.save_paired_plaque_check(**args)
            size = len(target.read_bytes())
            target.unlink()

            with patch("engraving.paired_plaque_check.MAX_BYTES", size-1):
                with self.assertRaises(WorkbenchError) as cap:
                    cmd.save_paired_plaque_check(**args)
                self.assertEqual(cap.exception.code, "PAIRED_CHECK_LIMIT")
                self.assertEqual(set(root.iterdir()), originals.keys())
            with patch("engraving.paired_plaque_check.MAX_BYTES", size):
                self.assertEqual(cmd.save_paired_plaque_check(**args)["bytes_written"], size)
            target.unlink()

            # A link is rejected even if its target would not yet exist. Some
            # Windows runners cannot create them; keep the other checks there.
            missing = root / "not-created.json"
            try:
                target.symlink_to(missing)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(WorkbenchError) as link:
                    cmd.save_paired_plaque_check(**args)
                self.assertEqual(link.exception.code, "INVALID_FILE")
                self.assertTrue(target.is_symlink())
                self.assertFalse(missing.exists())
                target.unlink()

            def damage(path, write, *, verify):
                def damaged(temporary):
                    temporary.write_bytes(b"{}")
                    verify(temporary)
                return _atomic_write(path, write, verify=damaged)

            with patch("engraving.paired_plaque_check._atomic_write", side_effect=damage):
                with self.assertRaises(WorkbenchError) as io:
                    cmd.save_paired_plaque_check(**args)
            self.assertEqual(io.exception.code, "IO_ERROR")
            self.assertEqual(cmd.get_document(), before)
            self.assertEqual({f: f.read_bytes() for f in root.iterdir()}, originals)

    def test_recipe_revision_and_save_as_changes_during_temporary_verification_leave_no_output(self):
        for change, error_code in (
            ("recipe", "PAIRED_SETUP_FILE_CHANGED"), ("revision", "STALE_DOCUMENT"),
            ("project", "PAIRED_SETUP_SOURCE_MISMATCH"),
        ):
            with self.subTest(change=change), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                cmd, args = self.prepare(root)
                recipe = root / RECIPE
                originals = {f: f.read_bytes() for f in root.iterdir()}
                accessed = []

                def write_and_mutate(path, write, *, verify):
                    def modify(temporary):
                        self.assertTrue(json.loads(temporary.read_bytes())["jobs"])
                        self.assertFalse(path.exists())
                        accessed.append(change)
                        if change == "recipe":
                            recipe.write_bytes(originals[recipe] + b" ")
                        elif change == "revision":
                            cmd.move_entities([cmd.document.drawing.entities[0].id], [1,0], **cmd.guard())
                        else:
                            # Save As changes path but not geometry revision.
                            cmd.save_project_as(root / "other.cad.json", **cmd.guard())
                            self.assertEqual(cmd.guard()["expected_revision"], args["expected_revision"])
                        verify(temporary)
                    return _atomic_write(path, write, verify=modify)

                with patch("engraving.paired_plaque_check._atomic_write", side_effect=write_and_mutate):
                    with self.assertRaises(WorkbenchError) as rejected:
                        cmd.save_paired_plaque_check(**args)
                self.assertEqual(rejected.exception.code, error_code)
                self.assertEqual(accessed, [change])
                expected = set(originals)
                if change == "project":
                    expected.add(root / "other.cad.json")
                if change == "recipe":
                    originals[recipe] += b" "
                self.assertEqual(set(root.iterdir()), expected)
                for f, raw in originals.items():
                    self.assertEqual(f.read_bytes(), raw)

    def test_strict_input_has_no_inline_jobs_machine_mode_or_implicit_destination(self):
        async def attempt():
            server = make_server(Path("."))
            args = dict(path=RECIPE, expected_sha256="a"*64, output_path=CHECK, **Commands().guard())
            for candidate in (
                args | {"expected_revision": True}, args | {"expected_revision": -1},
                args | {"expected_sha256": "unchecked"}, args | {"jobs": setup_jobs()},
                args | {"machine_format": "json"}, args | {"output_path": ""},
                {k: v for k, v in args.items() if k != "output_path"},
            ):
                with self.subTest(candidate=candidate), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, candidate)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(attempt())
            wire.assert_not_called()
