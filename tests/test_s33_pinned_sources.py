"""Public pinned source recipe and bounded CPython catalog; no network or Windows execution."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import test_s33_offline_runtime as offline

builder = offline.builder
ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / "docs" / "s33-inputs-win-amd64-py312.json"
GUIDE = ROOT / "docs" / "s33-pinned-windows-sources.md"
INDEX_SHA = "589de190d22b93c5e74d3dcb34e33d096683c0ddf1ed8b41f635eae89e655f9a"


class SourceIndexTests(unittest.TestCase):
    def test_recipe_is_consumable_with_all_locked_names_versions_tags_and_sources(self):
        raw = RECIPE.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), INDEX_SHA)
        # This schema check also works for a Windows text-mode checkout. The builder
        # still uses the exact lock from the separately sealed candidate archive.
        lines = (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
        pins = builder.core._pins(lines)
        version, python, wheels, _ = builder._inputs(RECIPE, INDEX_SHA, pins)
        self.assertEqual((version, python[0].name, python[1]), ("3.12.10", *builder.CATALOG_EMBED))
        self.assertEqual(len(wheels), len(lines))
        self.assertEqual(len(wheels), 39)
        doc = GUIDE.read_text(encoding="utf-8")
        self.assertIn(INDEX_SHA, doc)
        for line in lines:
            name, ver = line.split("==")
            p, _, info = wheels[builder.requirements.normalized(name)]
            self.assertEqual(info.version, ver)
            self.assertIn("[`" + p.name + "`](https://files.pythonhosted.org/", doc)
            self.assertIn("/" + p.name + ")", doc)
            self.assertIn("https://pypi.org/pypi/" + name + "/" + ver + "/json)", doc)
        for point in ("runtime_built", "INVALID_EMBED_LAYOUT", "UNSUPPORTED_WHEEL_LAYOUT"):
            self.assertIn(point, doc)


class OptionalCatalogTests(unittest.TestCase):
    setUp = offline.OfflineRuntimeTests.setUp
    work_state = offline.OfflineRuntimeTests.work_state
    source = offline.OfflineRuntimeTests.source
    bundle = offline.OfflineRuntimeTests.bundle
    cli = offline.OfflineRuntimeTests.cli
    windows_cli = offline.OfflineRuntimeTests.windows_cli
    args = staticmethod(offline.OfflineRuntimeTests.args)
    workspace_files = offline.OfflineRuntimeTests.workspace_files
    artifacts = offline.OfflineRuntimeTests.artifacts
    wheel = offline.OfflineRuntimeTests.wheel
    index = offline.OfflineRuntimeTests.index
    build = offline.OfflineRuntimeTests.build

    def test_unlisted_catalog_is_refused_even_with_matching_archive_digest(self):
        pkg = self.bundle("10.5.1")
        folder, embed, wheels = self.artifacts(pkg)
        with offline.ZipFile(embed) as z:
            fields = {name: z.read(name) for name in z.namelist()}
        target = self.parent / "not produced"
        for name, code in (("python.cat", "UNKNOWN_PYTHON_CATALOG"), ("other.cat", "INVALID_EMBED_LAYOUT"),
                           ("Python.CAT", "INVALID_EMBED_LAYOUT")):
            with self.subTest(name=name):
                offline.zip_fields(embed, fields | {name: b"synthetic inert catalog"})
                self.build(pkg, self.index(folder, embed, wheels), target, status="refused", code=code)
                self.assertFalse(target.exists())
        self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))

    def test_registered_catalog_is_retained_and_reverified_not_a_trust_anchor(self):
        pkg = self.bundle("10.5.2")
        folder, embed, wheels = self.artifacts(pkg)
        payload = b"synthetic inert bytes, never interpreted"
        with offline.ZipFile(embed) as z:
            fields = {name: z.read(name) for name in z.namelist()}
        offline.zip_fields(embed, fields | {"python.cat": payload})
        index = self.index(folder, embed, wheels)
        target = self.parent / "produced"
        runtime = target / "runtime"
        manifest = target / builder.MANIFEST
        # No vendor bytes committed. Substitute only the test fixture's two seals:
        # every archive, member, name, identity, stage and readback check is real.
        with patch.object(builder, "CATALOG_EMBED", (embed.name, sha256(embed.read_bytes()).hexdigest())):
            for size, digest in ((len(payload) + 1, sha256(payload).hexdigest()), (len(payload), "0" * 64)):
                with patch.object(builder.windows, "CATALOG_SEAL", (size, digest)):
                    with self.assertRaises(builder.core.CandidateError) as exc:
                        builder.build_runtime(pkg[0], pkg[1], *index, target)
                    self.assertEqual(exc.exception.code, "UNKNOWN_PYTHON_CATALOG")
                    self.assertFalse(target.exists())
            with patch.object(builder.windows, "CATALOG_SEAL", (len(payload), sha256(payload).hexdigest())):
                result = builder.build_runtime(pkg[0], pkg[1], *index, target)
                self.assertEqual(result["status"], "runtime_built")
                self.assertEqual((runtime / "python.cat").read_bytes(), payload)
                row = next(x for x in json.loads(manifest.read_bytes())["files"] if x["path"] == "python.cat")
                self.assertEqual(row, {"path": "python.cat", "bytes": len(payload), "sha256": sha256(payload).hexdigest()})
                (runtime / "python.cat").write_bytes(b"!" * len(payload))
                with self.assertRaises(builder.core.CandidateError) as exc:
                    builder.windows.verify_runtime(runtime, manifest, result["runtime_sha256"], pkg[2])
                self.assertEqual(exc.exception.code, "RUNTIME_FILE_MISMATCH")
        # A freshly sealed manifest from a separate producer cannot admit arbitrary
        # catalog bytes under the shipped constants either, even via VerifyRuntime.
        sealed = offline.base.independent_venv_manifest(runtime, pkg[2], manifest)
        self.windows_cli("check-runtime", bundle=pkg, runtime=sealed, error="UNKNOWN_PYTHON_CATALOG")
        self.workspace_files()

    @unittest.skipUnless(os.environ.get("ENGRAVING_S33_REFERENCE_EMBED"), "Optional official CPython ZIP not provided")
    def test_actual_builder_and_verifier_with_official_zip_and_synthetic_wheels(self):
        """Opt-in offline; the published outer hash is a prerequisite, not learned from input."""
        original = Path(os.environ["ENGRAVING_S33_REFERENCE_EMBED"])
        self.assertEqual(original.name, builder.CATALOG_EMBED[0])
        self.assertEqual(original.stat().st_size, 11133606)
        self.assertEqual(sha256(original.read_bytes()).hexdigest(), builder.CATALOG_EMBED[1])
        pkg = self.bundle("10.5.3")
        folder, embed, wheels = self.artifacts(pkg)
        shutil.copyfile(original, embed)
        result = self.build(pkg, self.index(folder, embed, wheels), self.parent / "official embed")
        self.assertEqual(result["wheel_count"], len(wheels))
        runtime = Path(result["runtime"])
        self.assertEqual(sha256((runtime / "python.cat").read_bytes()).hexdigest(), builder.windows.CATALOG_SEAL[1])
        verified = self.windows_cli("check-runtime", bundle=pkg,
                                    runtime=(runtime, Path(result["runtime_manifest"]), result["runtime_sha256"]))
        self.assertEqual(verified["status"], "runtime_verified")


if __name__ == "__main__":
    unittest.main()
