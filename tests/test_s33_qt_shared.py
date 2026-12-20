"""Pinned Qt members may share one file; all source copies still prove ownership and bytes."""

from base64 import urlsafe_b64encode
from collections import defaultdict
from contextlib import redirect_stdout
import csv
from hashlib import file_digest, sha256
from io import StringIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_s33_offline_runtime as offline

builder = offline.builder
qt = builder.qt_shared
STUB = "PySide6/Qt3DAnimation.pyi"
SOURCE = "PySide6/__init__.py"
PAIR = ("pyside6", "pyside6-addons")
ALL = ("pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "pyside6-webengine")
STUB_BYTES = b"int_flag: int\n"
SOURCE_BYTES = b"raise AssertionError('never execute wheel source in the builder')\n"
CACHE_NAMES = sorted(qt.ESSENTIALS_CACHE_DISCARDS)
CACHE_DATA = {CACHE_NAMES[0]: b"opaque cache fixture A", CACHE_NAMES[1]: b"opaque cache fixture B"}
INDEX = offline.SCRIPT.parents[1] / "docs" / "s33-inputs-win-amd64-py312.json"


class PinnedQtEvidenceTests(unittest.TestCase):
    def test_catalog_is_exact_and_bound_to_source_index(self):
        rows = {row["path"]: row["sha256"] for row in json.loads(INDEX.read_bytes())["wheels"]}
        self.assertEqual(set(qt.WHEELS), set(ALL))
        self.assertEqual(dict(qt.WHEELS.values()), {path: rows[path] for path, _ in qt.WHEELS.values()})
        self.assertEqual(len(qt.MEMBERS), 66)
        self.assertEqual(len({k.casefold() for k in qt.MEMBERS}), 66)
        non_stubs = {"PySide6/__init__.py", "PySide6/_config.py",
                     "PySide6/_git_pyside_version.py", "PySide6/py.typed"}
        self.assertEqual({name for name in qt.MEMBERS if not name.endswith(".pyi")}, non_stubs)
        for name, (owners, size, digest) in qt.MEMBERS.items():
            self.assertTrue(builder._literal_member(name) and name.startswith("PySide6/") and name.count("/") == 1)
            self.assertIn(owners, (PAIR, ("pyside6", "pyside6-essentials"), ("pyside6", "pyside6-pdf"),
                                   ("pyside6", "pyside6-webengine"), ALL))
            self.assertEqual(owners == ALL, name in non_stubs)
            self.assertTrue(0 < size <= 2 * 1024 * 1024 and builder.core.sha(digest))

    @unittest.skipUnless(os.environ.get("ENGRAVING_S33_REFERENCE_QT_DIR"), "Optional original Qt wheels not provided")
    def test_exact_upstream_overlap_and_owner_records(self):
        folder = Path(os.environ["ENGRAVING_S33_REFERENCE_QT_DIR"])
        seen = defaultdict(list)
        original = {}
        for owner, (filename, digest) in qt.WHEELS.items():
            with (folder / filename).open("rb") as stream:
                self.assertEqual(file_digest(stream, "sha256").hexdigest(), digest)
            with ZipFile(folder / filename) as archive:
                active = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
                self.assertFalse(any(part.split("/")[0].endswith(".data") for part in active))
                record, = [name for name in active if name.endswith(".dist-info/RECORD")]
                rows = {name: (checksum, size) for name, checksum, size in
                        csv.reader(StringIO(archive.read(record).decode("utf-8"), newline=""))}
                self.assertEqual(rows.keys(), active)
                caches = {name for name in active if "__pycache__" in name.split("/") or name.endswith(".pyc")}
                self.assertEqual(caches, set(CACHE_NAMES) if owner == "pyside6-essentials" else set())
                for name in caches:
                    raw = archive.read(name)
                    self.assertEqual((len(raw), sha256(raw).hexdigest()), qt.ESSENTIALS_CACHE_DISCARDS[name])
                    self.assertFalse(builder._literal_member(name))
                    marker = urlsafe_b64encode(sha256(raw).digest()).decode().rstrip("=")
                    self.assertEqual(rows[name], ("sha256=" + marker, str(len(raw))))
                for name in active:
                    seen[name].append(owner)
                    if name in qt.MEMBERS:
                        raw = archive.read(name)
                        data = qt.MEMBERS[name]
                        self.assertEqual((len(raw), sha256(raw).hexdigest()), data[1:])
                        self.assertEqual(original.setdefault(name, raw), raw)
                        marker = urlsafe_b64encode(sha256(raw).digest()).decode().rstrip("=")
                        self.assertEqual(rows[name], ("sha256=" + marker, str(len(raw))))
        self.assertEqual({key: tuple(owners) for key, owners in seen.items() if len(owners) > 1},
                         {name: seal[0] for name, seal in qt.MEMBERS.items()})


class QtRuntimeTests(unittest.TestCase):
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

    def prepare(self):
        self.pkg = self.bundle("10.6.1")
        self.folder, self.embed, self.wheels = self.artifacts(self.pkg)
        self.out = self.parent / "new runtime"
        self.part(STUB_BYTES)
        self.part(STUB_BYTES, "pyside6-addons")

    def part(self, stub, owner="pyside6", *, extras=None, **wheel_args):
        members = {} if stub is None else {STUB: stub}
        version = "6.12.0.140" if owner in ("pyside6-pdf", "pyside6-webengine") else "6.12.0"
        artifact = self.wheel(self.folder, owner, version, tag="cp310-abi3-win_amd64",
                              members=members | (extras or {}), **wheel_args)
        self.wheels[owner] = artifact

    @staticmethod
    def row(owners, payload):
        return owners, len(payload), sha256(payload).hexdigest()

    def perform_build(self, *, status="runtime_built", code=None, registered=PAIR, shares=None, absent=True):
        # Source seals are the test fixtures' known bytes only. CLI argument
        # parsing, wheel/RECORD checks, staging and final verification are real.
        parts = {owner: (self.wheels[owner].name, sha256(self.wheels[owner].read_bytes()).hexdigest())
                 for owner in registered}
        data = {STUB: self.row(PAIR, STUB_BYTES)} if shares is None else shares
        index, fingerprint = self.index(self.folder, self.embed, self.wheels)
        argv = ["build", "--package", str(self.pkg[0]), "--sha256", self.pkg[1], "--inputs", str(index),
                "--inputs-sha256", fingerprint, "--output", str(self.out)]
        output = StringIO()
        with patch.object(qt, "WHEELS", parts), patch.object(qt, "MEMBERS", data), redirect_stdout(output):
            exitcode = builder.main(argv)
        result = json.loads(output.getvalue())
        self.assertEqual(exitcode, int(status != "runtime_built"), result)
        self.assertEqual(result["status"], status)
        if code is not None:
            self.assertEqual(result["code"], code, result)
        if status == "refused":
            self.assertFalse(self.out.exists())
            if absent:
                self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))
        self.workspace_files()
        return result

    def test_both_groups_write_once_and_preserve_each_record(self):
        self.prepare()
        for owner in ALL:
            self.part(STUB_BYTES if owner in PAIR else None, owner, extras={SOURCE: SOURCE_BYTES})
        written = []
        original_open = builder.Staged.open

        def count(self_stage, path):
            written.append(path)
            return original_open(self_stage, path)

        shares = {STUB: self.row(PAIR, STUB_BYTES), SOURCE: self.row(ALL, SOURCE_BYTES)}
        with patch.object(builder.Staged, "open", count):
            result = self.perform_build(registered=ALL, shares=shares)
        runtime = Path(result["runtime"])
        manifest = Path(result["runtime_manifest"])
        files = json.loads(manifest.read_bytes())["files"]
        for member, payload in ((STUB, STUB_BYTES), (SOURCE, SOURCE_BYTES)):
            name = builder.windows.SITE + "/" + member
            self.assertEqual(written.count("runtime/" + name), 1)
            self.assertEqual((runtime / name).read_bytes(), payload)
            self.assertEqual([item for item in files if item["path"] == name],
                             [{"path": name, "bytes": len(payload), "sha256": sha256(payload).hexdigest()}])
            for owner in ALL:
                version = "6.12.0.140" if owner in ("pyside6-pdf", "pyside6-webengine") else "6.12.0"
                location = runtime / builder.windows.SITE / f"{owner.replace('-', '_')}-{version}.dist-info/RECORD"
                with location.open(encoding="utf8", newline="") as stream:
                    recorded = [row for row in csv.reader(stream) if row[0] == member]
                digest = urlsafe_b64encode(sha256(payload).digest()).decode().rstrip("=")
                owners = PAIR if member == STUB else ALL
                self.assertEqual(recorded, [[member, "sha256=" + digest, str(len(payload))]] if owner in owners else [])
        self.assertEqual(self.windows_cli("check-runtime", bundle=self.pkg,
                                          runtime=(runtime, manifest, result["runtime_sha256"]))["status"],
                         "runtime_verified")

    def test_unknown_rebuilt_and_additional_owners_are_not_generic_collision_exceptions(self):
        self.prepare()
        # Same pinned upstream names, newly hashed bytes; no trusted seal,
        # even though both copies independently match their RECORDs.
        index = self.index(self.folder, self.embed, self.wheels)
        self.build(self.pkg, index, self.out, status="refused", code="OUTPUT_COLLISION")
        self.perform_build(status="refused", code="OUTPUT_COLLISION", registered=PAIR[:1])
        self.part(STUB_BYTES, "pyside6-essentials")
        self.perform_build(status="refused", code="OUTPUT_COLLISION", registered=PAIR + ("pyside6-essentials",))
        outsider = self.wheel(self.folder, "attrs", "26.1.0", members={STUB: STUB_BYTES})
        self.wheels["attrs"] = outsider
        self.perform_build(status="refused", code="OUTPUT_COLLISION")

    def test_missing_registered_copy_cannot_publish_partial_group(self):
        self.prepare()
        self.part(None, "pyside6-addons")
        result = self.perform_build(status="refused", code="QT_SHARED_OWNERS_INCOMPLETE")
        self.assertIn(STUB, result["message"])

    def test_real_duplicate_bytes_and_its_own_record_are_checked(self):
        self.prepare()
        for raw in (STUB_BYTES + b"more", b"?" * len(STUB_BYTES)):
            with self.subTest(raw=raw):
                self.part(raw, "pyside6-addons")
                self.perform_build(status="refused", code="QT_SHARED_MEMBER_MISMATCH")
        self.part(STUB_BYTES, "pyside6-addons", record_override=lambda rows: [
            (name, "sha256=" + "A" * 43, size) if name == STUB else (name, hashed, size)
            for name, hashed, size in rows])
        self.perform_build(status="refused", code="WHEEL_RECORD_MISMATCH")

    def test_alias_remap_link_and_native_duplicate_remain_refused(self):
        self.prepare()
        for alias in ("pyside6/qt3DAnimation.pyi", "{data}/platlib/" + STUB):
            with self.subTest(alias=alias):
                self.part(None, "pyside6-addons", extras={alias: STUB_BYTES})
                self.perform_build(status="refused", code="OUTPUT_COLLISION")
        self.part(STUB_BYTES, "pyside6-addons", special=STUB)
        self.perform_build(status="refused", code="INVALID_ARCHIVE_MEMBER")
        self.part(STUB_BYTES, "pyside6-addons", extras={"PySide6/QtCore.pyd": offline.base.x64_pe()})
        self.perform_build(status="refused", code="OUTPUT_COLLISION")

    def test_staged_same_size_tamper_is_rejected_before_second_copy(self):
        self.prepare()
        checked = builder.Staged.shared_bytes

        def changed(stage, relative, size, digest):
            (stage.root / relative).write_bytes(b"?" * size)
            return checked(stage, relative, size, digest)

        with patch.object(builder.Staged, "shared_bytes", changed):
            self.perform_build(status="refused", code="OUTPUT_CHANGED")

    def test_same_byte_substitute_is_not_the_written_managed_file(self):
        self.prepare()
        checked = builder.Staged.shared_bytes

        def swapped(stage, relative, size, digest):
            original = stage.root / relative
            substitute = stage.root / "foreign"
            substitute.write_bytes(original.read_bytes())
            substitute.replace(original)
            return checked(stage, relative, size, digest)

        with patch.object(builder.Staged, "shared_bytes", swapped):
            self.perform_build(status="refused", code="OUTPUT_CHANGED", absent=False)
        # Failed cleanup does not unlink an unknown replacement.
        foreign, = self.parent.glob(".engraving-runtime-*/runtime/Lib/site-packages/" + STUB)
        self.assertEqual(foreign.read_bytes(), STUB_BYTES)

    def cached_essentials(self, members=CACHE_DATA, **wheel_args):
        self.part(None, "pyside6-essentials", extras=members, **wheel_args)

    def build_cache_fixture(self, *, caches=CACHE_DATA, **args):
        stamps = {name: (len(raw), sha256(raw).hexdigest()) for name, raw in caches.items()}
        wheel = self.wheels["pyside6-essentials"]
        seal = wheel.name, sha256(wheel.read_bytes()).hexdigest()
        with patch.object(qt, "ESSENTIALS_CACHE_DISCARDS", stamps), patch.object(qt, "ESSENTIALS_CACHE_WHEEL", seal):
            return self.perform_build(registered=PAIR + ("pyside6-essentials",), **args)

    def test_cache_is_verified_and_absent_even_from_runtime_record(self):
        self.prepare()
        self.cached_essentials()
        staged = []
        original_open = builder.Staged.open

        def observe(stage, name):
            staged.append(name)
            return original_open(stage, name)

        with patch.object(builder.Staged, "open", observe):
            result = self.build_cache_fixture()
        self.assertEqual(result["omitted_pyside6_essentials_caches"], CACHE_NAMES)
        self.assertFalse(any("__pycache__" in path.split("/") or path.endswith(".pyc") for path in staged))
        runtime = Path(result["runtime"])
        site = runtime / builder.windows.SITE
        manifest = Path(result["runtime_manifest"])
        record = site / "pyside6_essentials-6.12.0.dist-info/RECORD"
        with record.open(encoding="utf-8", newline="") as stream:
            paths = {row[0] for row in csv.reader(stream)}
        self.assertFalse(paths & set(CACHE_NAMES))
        self.assertIn("synth_pyside6_essentials/__init__.py", paths)
        hashes = json.loads(manifest.read_bytes())["files"]
        self.assertFalse(any(name["path"].endswith(".pyc") for name in hashes))
        self.assertEqual(self.windows_cli("check-runtime", bundle=self.pkg,
                               runtime=(runtime, manifest, result["runtime_sha256"]))["status"], "runtime_verified")
        # Even an independently rehashed runtime with the precise cache path
        # and bytes cannot adopt this ingestion-only exception.
        unexpected = site / CACHE_NAMES[0]
        unexpected.parent.mkdir(parents=True, exist_ok=True)
        unexpected.write_bytes(CACHE_DATA[CACHE_NAMES[0]])
        sealed = offline.base.independent_venv_manifest(runtime, self.pkg[2], manifest)
        self.windows_cli("check-runtime", bundle=self.pkg, runtime=sealed, error="INVALID_RUNTIME_MANIFEST")

    def test_unknown_repacked_or_wrong_tag_cache_cannot_be_ingested(self):
        self.prepare()
        self.part(None, "pyside6")
        self.part(None, "pyside6-addons")
        self.cached_essentials()
        index = self.index(self.folder, self.embed, self.wheels)
        self.build(self.pkg, index, self.out, status="refused", code="INVALID_ARCHIVE_MEMBER")
        original = self.wheels["pyside6-essentials"]
        wrong_name = original.with_name(original.name.replace("win_amd64", "win_arm64"))
        wrong_name.write_bytes(original.read_bytes())
        self.wheels["pyside6-essentials"] = wrong_name
        self.build_cache_fixture(status="refused", code="INVALID_WHEEL_TAG")
        self.cached_essentials(field_tag="cp311-abi3-win_amd64")
        self.build_cache_fixture(status="refused", code="INVALID_WHEEL_METADATA")

    def test_discard_needs_narrow_path_type_and_valid_container(self):
        self.prepare()
        path = CACHE_NAMES[0]
        for alias in (path.replace("PySide6", "pyside6"), path.replace("314", "312"),
                      "{data}/platlib/" + path, path.replace("__init__", "another")):
            with self.subTest(alias=alias):
                self.cached_essentials(CACHE_DATA | {alias: b"a different entry"})
                self.build_cache_fixture(status="refused", code="INVALID_ARCHIVE_MEMBER")
        self.cached_essentials(special=path)
        self.build_cache_fixture(status="refused", code="INVALID_ARCHIVE_MEMBER")
        self.cached_essentials()
        artifact = self.wheels["pyside6-essentials"]
        artifact.write_bytes(artifact.read_bytes()[:-1])
        self.build_cache_fixture(status="refused", code="INVALID_ARCHIVE")

    def test_discard_requires_both_members_actual_bytes_and_complete_original_record(self):
        self.prepare()
        path, other = CACHE_NAMES
        for altered in ({other: CACHE_DATA[other]}, CACHE_DATA | {path: b"longer cache payload." * 3},
                        CACHE_DATA | {path: b"?" * len(CACHE_DATA[path])}):
            self.cached_essentials(altered)
            self.build_cache_fixture(status="refused", code="QT_CACHE_MEMBER_MISMATCH")
        self.cached_essentials(record_override=lambda rows: [row for row in rows if row[0] != path])
        self.build_cache_fixture(status="refused", code="INVALID_WHEEL_RECORD")
        self.cached_essentials(record_override=lambda rows: [
            (name, "sha256=" + "A" * 43, size) if name == path else (name, hashed, size)
            for name, hashed, size in rows])
        self.build_cache_fixture(status="refused", code="WHEEL_RECORD_MISMATCH")

    def test_same_byte_replacement_after_place_cannot_attest_output(self):
        self.prepare()
        move = builder._new_directory

        def swapped(source, target):
            move(source, target)
            shared = target / "runtime" / builder.windows.SITE / STUB
            substitute = target / "foreign"
            substitute.write_bytes(shared.read_bytes())
            substitute.replace(shared)

        with patch.object(builder, "_new_directory", swapped):
            result = self.perform_build(status="runtime_placed_unverified", code="OUTPUT_CHANGED")
        shared = self.out / "runtime" / builder.windows.SITE / STUB
        self.assertEqual(shared.read_bytes(), STUB_BYTES)
        self.assertIsNone(result["runtime_sha256"])


if __name__ == "__main__":
    unittest.main()
