"""S01 tests with optional local inventory verification; run on the local acceptance machine."""

from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.dev_fixtures import FixtureSetupError, load_fixture_workspace, main, write_synthetic_samples


def index(fixture_root, entries):
    for name, payload in entries.items():
        path = fixture_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    (fixture_root / "SHA256SUMS").write_text(
        "".join(f"{sha256(payload).hexdigest()}  {name}\r\n" for name, payload in entries.items()),
        encoding="utf-8", newline="",
    )


class DevFixtureTests(unittest.TestCase):
    def test_checksum_inventory_and_read_only_roles_do_not_mix(self):
        with TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            source, fixture_root, output = (base / n for n in ("source", "vendor-data", "new-output"))
            source.mkdir()
            fixture_root.mkdir()
            entries = {
                "计划/示例 A.JDP": b"design one", "drawings/panel b.dxf": b"design two",
                "archived/fixture.ENG": b"reference", "mixed.npz": b"mixed archive",
                "comparison.json": b"{}", "local-notes.md": b"# notes",
            }
            index(fixture_root, entries)
            env = {"ENGRAVING_FIXTURES": str(fixture_root)}
            ws = load_fixture_workspace(output, environ=env, source_roots=[source])
            self.assertEqual(ws.fixture_root, fixture_root)
            self.assertEqual(ws.output_root, output)
            self.assertFalse(output.exists())
            self.assertEqual([row.relative_name for row in ws.listed("design")], list(entries)[:2])
            self.assertEqual([row.relative_name for row in ws.listed("reference")], list(entries)[2:5])
            self.assertEqual([row.relative_name for row in ws.listed("support")], list(entries)[5:])
            self.assertEqual(ws.listed("design")[0].sha256, sha256(b"design one").hexdigest())
            with ws.open_design("计划/示例 A.JDP") as readable:
                self.assertEqual(readable.mode, "rb")
                self.assertEqual(readable.read(), b"design one")
            with ws.open_reference("archived/fixture.ENG") as readable:
                self.assertEqual(readable.read(), b"reference")
            for name in ("archived/fixture.ENG", "mixed.npz", "comparison.json", "local-notes.md"):
                with self.subTest(name=name), self.assertRaises(FixtureSetupError):
                    ws.open_design(name)
            with self.assertRaises(FixtureSetupError):
                ws.open_reference("drawings/panel b.dxf")
            (fixture_root / "unlisted.dxf").write_bytes(b"not declared")
            with self.assertRaises(FixtureSetupError):
                ws.open_design("unlisted.dxf")
            self.assertFalse(output.exists())
            # CLI inventory is summary-only, not a list of private filenames or paths.
            exported = io.StringIO()
            with patch("engraving.dev_fixtures.os.environ", env), redirect_stdout(exported):
                self.assertEqual(main(["inspect", "--output-dir", str(output)]), 0)
            self.assertEqual(json.loads(exported.getvalue()),
                             {"configured": True, "counts": {"design": 2, "reference": 3, "support": 1}})
            self.assertFalse(output.exists())

    def test_manifest_refuses_unsafe_names_duplicates_and_missing_files(self):
        with TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root, output = base / "private", base / "output"
            root.mkdir()
            manifest = root / "SHA256SUMS"
            env = {"ENGRAVING_FIXTURES": str(root)}
            digest = "a" * 64
            cases = (
                "not a hash  outline.dxf", f"{digest}  ../escape.dxf", f"{digest}  X:/escape.dxf",
                f"{digest}  nested\\escape.dxf", f"{digest}  nested/./escape.dxf",
                f"{digest}  /escape.dxf", f"{digest}  CON.dxf", f"{digest}  .git/config",
                f"{digest}  a.dxf\n{digest} *A.DXF", f"{digest}  SHA256SUMS",
            )
            for bad in cases:
                with self.subTest(bad=bad):
                    manifest.write_text(bad + "\n", encoding="utf-8")
                    with self.assertRaises(FixtureSetupError):
                        load_fixture_workspace(output, environ=env, source_roots=[])
            manifest.write_text(f"{digest} *missing.dxf\n", encoding="utf-8")
            ws = load_fixture_workspace(output, environ=env, source_roots=[])
            with self.assertRaises(FixtureSetupError):
                ws.open_design("missing.dxf")
            self.assertFalse(output.exists())

    def test_refuses_overlapping_source_fixture_and_output_roots(self):
        with TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            source, private = base / "src", base / "private"
            source.mkdir()
            private.mkdir()
            index(private, {"plain.dxf": b"test"})
            env = {"ENGRAVING_FIXTURES": str(private)}
            for output in (private, private / "generated", source, source / "generated", base):
                with self.subTest(output=output), self.assertRaisesRegex(FixtureSetupError, "彼此隔离"):
                    load_fixture_workspace(output, environ=env, source_roots=[source])
            misplaced = source / "misplaced"
            misplaced.mkdir()
            with self.assertRaisesRegex(FixtureSetupError, "彼此隔离"):
                load_fixture_workspace(base / "generated", environ={"ENGRAVING_FIXTURES": str(misplaced)},
                                       source_roots=[source])
            with self.assertRaisesRegex(FixtureSetupError, "无效"):
                load_fixture_workspace(base / "generated", environ={"ENGRAVING_FIXTURES": str(base / "absent")},
                                       source_roots=[source])

    def test_manifest_link_and_authorized_entry_cannot_escape_by_alias(self):
        with TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root, outside = base / "private", base / "outside"
            root.mkdir()
            outside.mkdir()
            (outside / "secret.dxf").write_bytes(b"not a fixture")
            digest = "b" * 64
            (outside / "SHA256SUMS").write_text(f"{digest}  bridge/secret.dxf\n", encoding="utf-8")
            manifest = root / "SHA256SUMS"
            try:
                manifest.symlink_to(outside / "SHA256SUMS")
                (root / "bridge").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("当前本地账号不允许创建符号链接")
            env = {"ENGRAVING_FIXTURES": str(root)}
            with self.assertRaisesRegex(FixtureSetupError, "符号链接"):
                load_fixture_workspace(base / "output", environ=env, source_roots=[])
            manifest.unlink()
            manifest.write_text(f"{digest}  bridge/secret.dxf\n", encoding="utf-8")
            ws = load_fixture_workspace(base / "output", environ=env, source_roots=[])
            with self.assertRaisesRegex(FixtureSetupError, "符号链接"):
                ws.open_design("bridge/secret.dxf")
            ws.output_root.symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(FixtureSetupError, "输出目录已改变"):
                write_synthetic_samples(ws)
            self.assertEqual({p.name for p in outside.iterdir()}, {"secret.dxf", "SHA256SUMS"})

    def test_synthetic_examples_do_not_require_private_inputs_and_never_overwrite(self):
        with TemporaryDirectory() as temp:
            target = Path(temp).resolve() / "generated"
            ws = load_fixture_workspace(target, environ={}, source_roots=[])
            self.assertIsNone(ws.fixture_root)
            self.assertEqual(ws.entries, ())
            with self.assertRaises(FixtureSetupError):
                ws.open_design("any.dxf")
            self.assertEqual({p.name for p in write_synthetic_samples(ws)},
                             {"grouped-curves.json", "asymmetric-heightfield.json", "two-panel-lines.dxf"})
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            groups = json.loads(before["grouped-curves.json"])
            self.assertEqual(groups["unit"], "mm")
            self.assertEqual(len({g["id"] for g in groups["groups"]}), 2)
            curves = [c for g in groups["groups"] for c in g["curves"]]
            bezier, line, arc = curves
            self.assertEqual(len(bezier["points"]), 4)
            self.assertEqual(bezier["points"][-1], line["points"][0])
            self.assertEqual((arc["type"], arc["sweep_deg"]), ("arc", 125))
            heights = json.loads(before["asymmetric-heightfield.json"])
            self.assertEqual(heights["axis_order"], "yx")
            self.assertEqual([len(row) for row in heights["height_z_mm"]], [4, 4, 4])
            self.assertNotEqual(*heights["pitch_xy_mm"])
            self.assertNotEqual(heights["height_z_mm"][0], heights["height_z_mm"][-1][::-1])
            drawing = ezdxf.readfile(target / "two-panel-lines.dxf")
            entities = {entity.dxf.layer: entity for entity in drawing.modelspace()}
            self.assertEqual(drawing.dxfversion, "AC1009")
            self.assertEqual(set(entities), {"PANEL_A_STROKE", "PANEL_A_CUT", "PANEL_B_STROKE", "PANEL_B_CUT"})
            self.assertFalse(entities["PANEL_A_STROKE"].is_closed)
            self.assertTrue(entities["PANEL_A_CUT"].is_closed and entities["PANEL_B_CUT"].is_closed)
            self.assertEqual(entities["PANEL_A_STROKE"].vertices[1].dxf.bulge, .25)
            self.assertLess(entities["PANEL_A_STROKE"].vertices[0].dxf.location.x, 0)
            self.assertGreater(entities["PANEL_B_STROKE"].dxf.center.x, 0)
            self.assertEqual(entities["PANEL_B_STROKE"].dxftype(), "ARC")
            with self.assertRaisesRegex(FixtureSetupError, "全新目录"):
                write_synthetic_samples(ws)
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, before)

    def test_acceptance_samples(self):
        with TemporaryDirectory() as temp:
            target = Path(temp).resolve() / "accept"
            ws = load_fixture_workspace(target, environ={}, source_roots=[])
            write_synthetic_samples(ws, acceptance=True)
            data = json.loads((target / "relief.json").read_bytes())
            z = data["height_z_mm"]
            self.assertEqual([len(row) for row in z], [33] * 33)
            self.assertEqual((z[8][7], z[23][24], max(z[0])), (4, 2, 0))
            self.assertEqual(len(data["groups"]), 2)
            for name, count, layer in (("base", 2, "DRAW"), ("plus", 3, "SHIFT"), ("minus", 1, "SHIFT")):
                space = ezdxf.readfile(target / (name + ".dxf")).modelspace()
                self.assertEqual({e.dxf.layer for e in space}, {layer})
                self.assertEqual(len(space.query("CIRCLE")), count)
                left, right, stroke, loop, cross = space.query("POLYLINE")
                self.assertTrue(left.is_closed and right.is_closed)
                self.assertLess(stroke.vertices[0].dxf.bulge, 0)
                self.assertFalse(loop.is_closed)
                self.assertEqual(loop.vertices[0].dxf.location, loop.vertices[-1].dxf.location)
                a, b, c, d = [v.dxf.location for v in cross.vertices]
                self.assertTrue(((a + b) / 2).isclose((c + d) / 2))
                first, repeat, last = space.query("LINE")
                self.assertEqual(first.dxf.start, repeat.dxf.start)
                self.assertEqual(first.dxf.end, repeat.dxf.end)
                self.assertAlmostEqual(first.dxf.end.distance(last.dxf.start), .002)
                self.assertAlmostEqual((first.dxf.end - first.dxf.start).angle_deg, 0 if name == "base" else 17)
                if name != "base":
                    self.assertLess(max(first.dxf.start.x, first.dxf.start.y), 0)

    def test_optional_local_inventory(self):
        with TemporaryDirectory() as temp:
            ws = load_fixture_workspace(Path(temp) / "unused")
            if ws.fixture_root is None:
                self.skipTest("未配置本地样件")
            for role, reader in (("design", ws.open_design), ("reference", ws.open_reference)):
                self.assertTrue(ws.listed(role))
                for entry in ws.listed(role):
                    digest = sha256()
                    with reader(entry.relative_name) as stream:
                        for chunk in iter(lambda: stream.read(1048576), b""):
                            digest.update(chunk)
                    if digest.hexdigest() != entry.sha256.lower():
                        self.fail("本地样件与登记摘要不一致")
