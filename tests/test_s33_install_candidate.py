"""S33 real CLI/ZIP cases on disposable, deliberately separate code and work data."""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install_candidate.py"
spec = spec_from_file_location("test_install_candidate_core", SCRIPT)
candidate = module_from_spec(spec)
sys.modules[spec.name] = candidate
spec.loader.exec_module(candidate)


class WorkbenchPackageTests(unittest.TestCase):
    def test_file_count_boundary_includes_project_metadata(self):
        with TemporaryDirectory() as folder:
            parent = Path(folder).resolve()
            checkout = SCRIPT.parents[1]
            root = parent / "source"
            modules = root / "src/engraving"
            modules.mkdir(parents=True)
            for name in candidate.REQUIRED:
                shutil.copyfile(checkout / name, root / name)
            for i in range(candidate.MAX_FILES - len(candidate.REQUIRED)):
                (modules / f"helper_{i}.py").write_bytes(b"")
            package = parent / "limit.zip"
            candidate.build_package(root, package)
            with ZipFile(package) as archive:
                self.assertEqual(len(archive.namelist()), candidate.MAX_FILES + 1)
            (modules / "extra.py").write_bytes(b"")
            refused = parent / "extra.zip"
            with self.assertRaises(candidate.CandidateError) as error:
                candidate.build_package(root, refused)
            self.assertEqual(error.exception.code, "PACKAGE_LIMIT")
            self.assertFalse(refused.exists())

    def test_current_workbench_fits_and_roundtrips_every_runtime_module(self):
        checkout = SCRIPT.parents[1]
        expected = candidate.FILES | {candidate.ICON} | {p.relative_to(checkout).as_posix()
                                      for p in (checkout / "src/engraving").glob("*.py")}
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "workbench.zip"
            candidate.build_package(checkout, path)
            package = candidate.verify_package(path, sha256(path.read_bytes()).hexdigest())
            self.assertEqual(set(package.payload), expected)
            for name in expected:
                self.assertEqual(package.payload[name], (checkout / name).read_bytes(), name)


class InstallCandidateTests(unittest.TestCase):
    def setUp(self):
        # Keep Windows fixture roots under a real per-user location, never system folders.
        fixture_parent = os.environ["LOCALAPPDATA"] if os.name == "nt" else None
        self.parent = Path(self.enterContext(TemporaryDirectory(dir=fixture_parent))).resolve()
        self.root = self.parent / "独立 程序"
        self.workspace = self.parent / "用户 工作区"
        self.root.mkdir()
        self.workspace.mkdir()
        (self.workspace / "原图.txt").write_bytes(b"example of irreplaceable user data")
        (self.workspace / "config").mkdir()
        (self.workspace / "config" / "setup.json").write_bytes(b'{"origin":[-4.25,5.125]}')
        self.witness = self.work_state()
        self.manager = candidate.InstallRoot(self.root, self.workspace)

    def work_state(self):
        return {path.relative_to(self.workspace).as_posix(): path.read_bytes() for path in self.workspace.rglob("*") if path.is_file()}

    def cli(self, command, *args, error=None, managed=False):
        scope = ["--root", str(self.root), "--workspace", str(self.workspace)] if managed else []
        reply = subprocess.run([sys.executable, "-B", str(SCRIPT), command, *scope, *map(str, args)],
                               check=False, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(reply.returncode, int(error is not None), reply.stdout + reply.stderr)
        payload = json.loads(reply.stdout)
        if error:
            self.assertEqual(payload["code"], error, payload)
            self.assertEqual(payload["status"], "refused")
        self.assertEqual(self.work_state(), self.witness)
        return payload

    def source(self, version, *, marker="first", name=None):
        root = self.parent / (name or f"src-{version}-{marker}")
        modules = root / "src" / "engraving"
        modules.mkdir(parents=True)
        checkout = SCRIPT.parent.parent
        project = (checkout / "pyproject.toml").read_text(encoding="utf-8")
        header, tail = project.split("version = ", 1)
        _, tail = tail.split("\n", 1)
        (root / "pyproject.toml").write_bytes(f'{header}version = "{version}"\n{tail}'.encode())
        (root / "requirements.lock").write_bytes((checkout / "requirements.lock").read_bytes())
        (root / "README.md").write_bytes("最小公开包\n".encode())
        (root / ".env").write_bytes(b"outside package allowlist")
        (root / "not-runtime.cad.json").write_bytes(b"local data, not app code")
        # Empty __init__ is normal. A runtime raising on import demonstrates the
        # package is inspected and copied, not imported or evaluated by the manager.
        (modules / "__init__.py").write_bytes(b"")
        (modules / "desktop.py").write_bytes(f'raise AssertionError("do not execute from installer: {marker}")\n'.encode())
        (modules / "mcp_bridge.py").write_bytes(b"def main():\n    return None\n")
        return root

    def build(self, version, *, marker="first"):
        src = self.source(version, marker=marker)
        path = self.parent / f"候选 {version} {marker}.zip"
        report = self.cli("build", "--source", src, "--output", path)
        return path, report["package_sha256"]

    @staticmethod
    def package_arguments(package):
        return ("--package", str(package[0]), "--sha256", package[1])

    def init(self):
        self.assertEqual(self.cli("init", managed=True)["status"], "initialized")

    def install(self, item, **kwargs):
        return self.cli("install", *self.package_arguments(item), managed=True, **kwargs)

    def record(self):
        return (self.root / candidate.STATE).read_bytes()

    def test_real_deterministic_package_exact_manifest_and_literal_no_replace(self):
        source = self.source("2.1.6")
        first, second = self.parent / "候选 一.zip", self.parent / "候选 二.zip"
        one = self.cli("build", "--source", source, "--output", first)
        two = self.cli("build", "--source", source, "--output", second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(one["package_sha256"], sha256(first.read_bytes()).hexdigest())
        self.assertEqual(two["package_sha256"], one["package_sha256"])
        self.assertEqual(one["platform"], {"os": "windows", "architecture": "x64", "python": "3.12"})
        with ZipFile(first) as verified:
            names = verified.namelist()
            manifest_raw = verified.read("manifest.json")
            manifest = json.loads(manifest_raw)
            self.assertEqual(sha256(manifest_raw).hexdigest(), one["manifest_sha256"])
            self.assertEqual(manifest["version"], "2.1.6")
            self.assertEqual(names, ["manifest.json", *["payload/" + path for path in sorted(candidate.REQUIRED)]])
            for entry in manifest["files"]:
                raw = verified.read("payload/" + entry["path"])
                self.assertEqual(raw, (source / entry["path"]).read_bytes())
                self.assertEqual(entry["bytes"], len(raw))
                self.assertEqual(entry["sha256"], sha256(raw).hexdigest())
        self.assertEqual(self.cli("verify", "--package", first, "--sha256", one["package_sha256"])["files"], one["files"])
        self.cli("build", "--source", source, "--output", first, error="ALREADY_EXISTS")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.cli("build", "--source", source, "--output", source / "nested.zip", error="UNSAFE_OUTPUT")
        self.assertFalse((source / "nested.zip").exists())
        self.assertFalse(list(self.parent.glob(".engraving-stage-*")))

    def test_real_upgrade_conflict_explicit_rollback_and_reversible_uninstall(self):
        prior = self.build("2.1.6")
        recent = self.build("2.2.0", marker="second")
        conflict = self.build("2.2.0", marker="different")
        self.init()
        self.assertEqual(self.install(prior)["active"], "2.1.6")
        self.assertEqual(self.install(recent)["previous"], "2.1.6")
        self.assertEqual(self.install(recent)["status"], "unchanged")
        record = self.record()
        self.install(prior, error="DOWNGRADE_REQUIRES_ROLLBACK")
        self.install(conflict, error="VERSION_CONFLICT")
        self.cli("rollback", "--version", "9.1.1", managed=True, error="UNKNOWN_VERSION")
        self.assertEqual(self.record(), record)
        unknown = self.root / candidate.VERSIONS / "other."
        # Normal file selected here is unknown, not silently considered a version.
        if os.name == "nt":
            unknown = unknown.with_name("other keep.txt")
        unknown.write_bytes(b"do not remove")
        self.assertEqual(self.cli("rollback", "--version", "2.1.6", managed=True)["active"], "2.1.6")
        state = self.cli("status", managed=True)
        self.assertTrue(state["active_verified"])
        self.assertEqual(state["unmanaged_versions"], [unknown.name])
        self.assertEqual([(item["version"], item["verified"]) for item in state["versions"]], [("2.1.6", True), ("2.2.0", True)])
        snapshots = {p: p.read_bytes() for p in (self.root / candidate.VERSIONS).rglob("*") if p.is_file()}
        off = self.cli("uninstall", managed=True)
        self.assertEqual((off["status"], off["active"], off["retained_versions"]), ("deactivated", None, ["2.1.6", "2.2.0"]))
        self.assertFalse(self.cli("status", managed=True)["active_verified"])
        self.assertEqual(self.cli("uninstall", managed=True)["status"], "unchanged")
        self.assertEqual(snapshots, {p: p.read_bytes() for p in snapshots})
        self.assertEqual(self.cli("rollback", "--version", "2.2.0", managed=True)["active"], "2.2.0")

    def test_expected_external_hash_and_invalid_validly_rehashed_contents_never_activate(self):
        source = self.build("3.1.0")
        self.init()
        self.install(source)
        record = self.record()
        self.cli("verify", "--package", source[0], "--sha256", "0"*64, error="PACKAGE_SHA_MISMATCH")
        with ZipFile(source[0]) as arc:
            entries = [(part.filename, arc.read(part)) for part in arc.infolist()]

        def spoof(name, pairs, *, compression=None, special=None):
            combined = BytesIO()
            with ZipFile(combined, "w") as archive:
                for path, raw in pairs:
                    info = ZipInfo(path)
                    info.create_system = 3
                    info.external_attr = ((stat.S_IFLNK if path == special else stat.S_IFREG) | 0o600) << 16
                    archive.writestr(info, raw, compress_type=ZIP_DEFLATED if path == compression else None)
            path = self.parent / (name+".zip")
            raw = combined.getvalue()
            path.write_bytes(raw)
            return path, sha256(raw).hexdigest()
        replaced = [(name, raw+b"changed" if name.endswith("desktop.py") else raw) for name, raw in entries]
        self.install(spoof("bad-bytes", replaced), error="PACKAGE_MISMATCH")
        self.install(spoof("compressed", entries, compression="payload/README.md"), error="INVALID_ARCHIVE")
        self.install(spoof("link", entries, special="payload/README.md"), error="INVALID_ARCHIVE")
        added = sorted(entries + [("payload/src/engraving/con.py", b"not ordinary Windows module")])
        self.install(spoof("alias", added), error="INVALID_ARCHIVE")
        added = sorted(entries + [("payload/../outside.txt", b"not allowed")])
        self.install(spoof("unlisted", added), error="INVALID_ARCHIVE")
        self.assertEqual(self.record(), record)
        self.assertFalse((self.parent / "outside.txt").exists())

    def test_reject_nonempty_overlapping_aliased_or_copied_management_roots(self):
        stray = self.root / "keep.txt"
        stray.write_bytes(b"not owned")
        self.cli("init", managed=True, error="INSTALL_ROOT_NOT_EMPTY")
        self.assertEqual(stray.read_bytes(), b"not owned")
        stray.unlink()
        self.cli("init", "--root", self.workspace, "--workspace", self.workspace, error="UNSAFE_INSTALL_ROOT")
        self.cli("init", "--root", self.parent, "--workspace", self.workspace, error="UNSAFE_INSTALL_ROOT")
        self.cli("init", "--root", str(self.root)+"/..", "--workspace", self.workspace, error="UNSAFE_PATH")
        if os.name != "nt":
            alias = self.parent / "folder-alias"
            alias.symlink_to(self.root, target_is_directory=True)
            self.cli("init", "--root", alias, "--workspace", self.workspace, error="UNSAFE_PATH")
        self.init()
        other = self.parent / "copied"
        shutil.copytree(self.root, other)
        self.cli("status", "--root", other, "--workspace", self.workspace, error="INVALID_INSTALL_STATE")
        self.assertEqual(self.cli("status", managed=True)["active"], None)

    def test_late_stage_io_and_atomic_pointer_failure_keep_old_trusted_version(self):
        one, two = self.build("4.2.1"), self.build("4.3.0")
        self.init()
        self.install(one)
        state = self.record()
        older = (self.root / candidate.VERSIONS / "4.2.1" / "src/engraving/desktop.py").read_bytes()

        real_flush = candidate._flush
        touched = []
        def partial(stream, raw):
            if Path(stream.name).name == "desktop.py":
                stream.write(raw[:9])
                touched.append(True)
                raise OSError("simulated partial payload write")
            return real_flush(stream, raw)
        with patch.object(candidate, "_flush", side_effect=partial):
            with self.assertRaisesRegex(OSError, "partial payload"):
                self.manager.install(*two)
        self.assertEqual(touched, [True])
        self.assertEqual(self.record(), state)
        self.assertFalse((self.root / candidate.VERSIONS / "4.3.0").exists())

        real_replace = os.replace
        foreign = self.root / candidate.VERSIONS / "4.3.0" / "another-owner.txt"
        def late_replace(source, target):
            if target == self.root / candidate.STATE:
                foreign.write_bytes(b"foreign file arrived before state swap")
                raise OSError("simulated pointer update failure")
            return real_replace(source, target)
        with patch.object(candidate.os, "replace", side_effect=late_replace):
            with self.assertRaisesRegex(OSError, "pointer update"):
                self.manager.install(*two)
        self.assertEqual(self.record(), state)
        self.assertEqual(foreign.read_bytes(), b"foreign file arrived before state swap")
        self.assertEqual(older, (self.root / candidate.VERSIONS / "4.2.1" / "src/engraving/desktop.py").read_bytes())
        self.assertEqual(self.cli("status", managed=True)["unmanaged_versions"], ["4.3.0"])
        self.assertFalse((self.root / candidate.LOCK).exists())
        self.assertFalse(list(self.root.glob(".engraving-stage-*")))
        self.install(two, error="ALREADY_EXISTS")

    def test_late_payload_change_after_first_verified_stage_blocks_pointer_swap(self):
        old, new = self.build("6.1.1"), self.build("6.2.2")
        self.init()
        self.install(old)
        state = self.record()
        flusher = candidate._flush
        def before_commit(stream, raw):
            flusher(stream, raw)
            if Path(stream.name).parent == self.root and Path(stream.name).name.startswith(".engraving-stage-"):
                path = self.root / candidate.VERSIONS / "6.2.2" / "src/engraving/desktop.py"
                existing = path.read_bytes()
                path.write_bytes(existing.replace(b"first", b"other"))
        with patch.object(candidate, "_flush", side_effect=before_commit):
            with self.assertRaises(candidate.CandidateError) as refusal:
                self.manager.install(*new)
        self.assertEqual(refusal.exception.code, "INSTALLED_MISMATCH")
        self.assertEqual(self.record(), state)
        self.assertTrue(self.cli("status", managed=True)["active_verified"])

    def test_existing_corrupt_version_never_replaced_other_version_can_recover(self):
        old, newer = self.build("7.2.3"), self.build("7.2.4")
        self.init()
        self.install(old)
        self.install(newer)
        changed = self.root / candidate.VERSIONS / "7.2.4" / "src/engraving/desktop.py"
        changed.write_bytes(b"# untrusted alteration\n")
        record = self.record()
        report = self.cli("status", managed=True)
        self.assertEqual(report["active"], "7.2.4")
        self.assertFalse(report["active_verified"])
        self.assertTrue(report["versions"][0]["verified"])
        self.install(newer, error="INSTALLED_MISMATCH")
        self.assertEqual(self.record(), record)
        self.assertEqual(self.cli("rollback", "--version", "7.2.3", managed=True)["active"], "7.2.3")
        unknown = changed.parent / "unmanaged.py"
        unknown.write_bytes(b"# untouched\n")
        self.cli("rollback", "--version", "7.2.4", managed=True, error="INSTALLED_MISMATCH")
        self.cli("uninstall", managed=True)
        self.assertEqual(unknown.read_bytes(), b"# untouched\n")
        self.assertEqual(changed.read_bytes(), b"# untrusted alteration\n")

    def test_workspace_lock_is_not_taken_over_and_staging_conflict_not_overwritten(self):
        item = self.build("8.2.3")
        self.init()
        lock = self.root / candidate.LOCK
        lock.mkdir()
        (lock / "sentinel").write_bytes(b"do not invalidate someone else's lock")
        self.install(item, error="INSTALL_ROOT_BUSY")
        self.assertIn("else's", (lock / "sentinel").read_text())
        (lock / "sentinel").unlink()
        lock.rmdir()
        version = self.root / candidate.VERSIONS / "8.2.3"
        version.mkdir()
        (version / "foreign").write_bytes(b"do not take over")
        self.install(item, error="ALREADY_EXISTS")
        self.assertEqual((version / "foreign").read_bytes(), b"do not take over")
        self.assertEqual(self.cli("status", managed=True)["unmanaged_versions"], [version.name])
