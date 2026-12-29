"""A509 synthetic local regressions. No real compiler, signer or installer."""
import importlib.util
import io
import json
from contextlib import redirect_stdout
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_STORED

import test_a1_candidate as a119

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "a509_distribution.py"
spec = importlib.util.spec_from_file_location("_a509_distribution_under_test", SCRIPT)
reviewer = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = reviewer
spec.loader.exec_module(reviewer)
engine, payload, core, freeze = reviewer.engine, reviewer.payload, reviewer.core, reviewer.freeze


def digest(raw):
    return sha256(raw).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), "-c", "core.autocrlf=false",
                                    "-c", "user.name=Synthetic Review",
                                    "-c", "user.email=synthetic@example.invalid", *args]).decode().strip()


class DistributionTests(unittest.TestCase):
    setUp = a119.InstalledCandidateTests.setUp
    source = a119.InstalledCandidateTests.source
    work_state = a119.InstalledCandidateTests.work_state
    runtime = a119.InstalledCandidateTests.runtime
    make_bundle = a119.InstalledCandidateTests.make_bundle

    def frozen(self, version="8.1.0", *, existing=None):
        src = self.source(version, marker="regular") if existing is None else existing
        # Repository fixture uses actual published lock/filenames, not actual
        # dependencies or private files. Every archive byte is synthetic.
        idx = json.loads((SCRIPT.parent.parent / freeze.INPUT_INDEX).read_bytes())
        inputs = self.parent / (version + "-inputs")
        inputs.mkdir()
        for row in [idx["python"], *idx["wheels"]]:
            raw = ("public synthetic " + row["path"]).encode("ascii")
            (inputs / row["path"]).write_bytes(raw)
            row["sha256"] = digest(raw)
        manifest = inputs / "index.json"
        manifest.write_bytes(core._json(idx))
        for name in freeze.HOST_SCRIPTS | freeze.BUILD_TEMPLATES:
            path = src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"public synthetic host" if name.startswith("scripts/") else b"public template")
        index = src / freeze.INPUT_INDEX
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_bytes(manifest.read_bytes())
        (src / ".gitignore").write_text(".env\n*.cad.json\nsrc/engraving/ignored_extra.py\n", encoding="utf-8")
        git(src, "init")
        git(src, "add", ".")
        git(src, "commit", "-m", "synthetic frozen public source")
        return src, git(src, "rev-parse", "HEAD"), git(src, "rev-parse", "HEAD^{tree}"), manifest, digest(manifest.read_bytes())

    def prepared(self):
        v = "8.2.0"
        path, _ = self.make_bundle(v)
        src = self.parent / f"src-{v}-regular"
        frozen = self.frozen(v, existing=src)
        data = json.loads(path.read_bytes())
        data["commit"], data["tree"] = frozen[1:3]
        path.write_bytes(core._json(data))
        setup_name = f"EngravingWorkbench-Setup-{v}-win-x64.exe"
        raw = bytearray(a119.s33.x64_pe())
        struct.pack_into("<H", raw, 64+22, 2)
        copies = []
        for folder in ("approved", "download"):
            parent = self.parent / folder
            parent.mkdir()
            file = parent / setup_name
            file.write_bytes(raw)
            copies.append(file)
        args = [*frozen[:3], path, digest(path.read_bytes()), *frozen[3:],
                copies[0], digest(raw), copies[1]]
        return args

    def test_git_frozen_exact_excludes_ignored_python_and_dirty_sources(self):
        src, commit, tree, _, _ = self.frozen()
        frozen = freeze.capture(src, commit, tree, extra=(freeze.INPUT_INDEX,))
        archive = self.parent / "synthetic.zip"
        core.build_package(src, archive)
        built = core.verify_package(archive, digest(archive.read_bytes()))
        frozen.compare(built)
        ignored = src / "src/engraving/ignored_extra.py"
        ignored.write_bytes(b"secret-like synthetic not permitted")
        self.assertEqual(git(src, "status", "--porcelain"), "")
        with self.assertRaisesRegex(ValueError, "未登记"):
            freeze.capture(src, commit, tree, extra=(freeze.INPUT_INDEX,))
        with self.assertRaises(ValueError):
            frozen.check()
        ignored.unlink()
        (src / "src/engraving/desktop.py").write_bytes(b"changed runtime")
        with self.assertRaises(ValueError):
            freeze.capture(src, commit, tree, extra=(freeze.INPUT_INDEX,))

    def test_matrix_tracks_exact_lock_and_never_grants_platform_support(self):
        src, _, _, manifest, checksum = self.frozen()
        lock = (src / "requirements.lock").read_bytes()
        table = reviewer.dependency_matrix(lock, manifest, checksum, verify_archives=True)
        self.assertEqual(len(table["wheels"]), len(lock.splitlines()))
        self.assertEqual(table["python"]["source_state"], "archive_bytes_match")
        self.assertTrue(all(x["native_compatibility"] == "not_verified" and
                            x["redistribution_right"] == "not_verified" for x in table["wheels"]))
        self.assertEqual(reviewer.platforms()[0]["support"], "local_acceptance_pending")
        self.assertTrue(all(x["support"] == "not_supported_by_current_package"
                            for x in reviewer.platforms()[1:]))
        idx = json.loads(manifest.read_bytes())
        (manifest.parent / idx["wheels"][0]["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "实际摘要"):
            reviewer.dependency_matrix(lock, manifest, checksum, verify_archives=True)

    def test_distribution_review_independent_copy_and_record_gate(self):
        args = self.prepared()
        missing = reviewer.review(*args)
        self.assertEqual(missing["status"], "blocked_pending_review")
        self.assertTrue(missing["download_bytes_match"])
        self.assertIn("authenticode_review", missing["blockers"])
        self.assertFalse(missing["release_authorized"])
        self.assertFalse(missing["native_execution_by_this_tool"])
        def item():
            return {"state": "verified", "record_sha256": "c"*64}
        record = {"schema": 1, "identity": missing["identity"], "source": item(),
                  "setup_payload": item(), "a118": item(),
                  "signature": item() | {"publisher_cert_sha256": "d"*64, "timestamp_state": "verified"},
                  "windows11": item() | {"architecture": "x64", "build": 26100,
                                            "checks": dict.fromkeys(reviewer.T11, "passed")}}
        file = self.parent / "local record.json"
        file.write_bytes(core._json(record))
        checked = reviewer.review(*args, file, digest(file.read_bytes()))
        self.assertEqual(checked["status"], "review_records_complete")
        self.assertFalse(checked["release_authorized"])
        self.assertEqual(checked["platforms"][0]["support"], "local_acceptance_pending")
        record["windows11"]["checks"]["real_mcp"] = "skipped"
        file.write_bytes(core._json(record))
        with self.assertRaisesRegex(ValueError, "未通过"):
            reviewer.review(*args, file, digest(file.read_bytes()))
        with self.assertRaisesRegex(ValueError, "独立普通文件"):
            reviewer.review(*args[:-1], args[-3])
        args[-1].write_bytes(b"unexpected replacement")
        with self.assertRaises(ValueError):
            reviewer.review(*args)

    def test_mismatched_evidence_and_diagnostic_output_do_not_leak_paths(self):
        args = self.prepared()
        baseline = reviewer.review(*args)
        record = self.parent / "sensitive-synthetic-name.json"
        identity = baseline["identity"] | {"setup_sha256": "a"*64}
        record.write_bytes(core._json({"schema": 1, "identity": identity,
                     "source": {}, "setup_payload": {}, "signature": {}, "a118": {}, "windows11": {}}))
        with self.assertRaisesRegex(ValueError, "不是本冻结"):
            reviewer.check_record(record, digest(record.read_bytes()), baseline["identity"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = reviewer.main(["matrix", "--lock", str(record), "--inputs", str(record),
                                  "--inputs-sha", "sensitive-value"])
        result = json.loads(buf.getvalue())
        self.assertNotEqual(code, 0)
        self.assertFalse(result["release_authorized"])
        for text in (str(record), "sensitive-synthetic-name", "sensitive-value"):
            self.assertNotIn(text, buf.getvalue())

    def test_readonly_runtime_review_rejects_extra_member_without_extracting(self):
        definition = self.make_bundle("8.3.0")
        path, checksum = definition
        candidate = payload.verify_bundle(path, checksum)
        before = {p.name for p in path.parent.iterdir()}
        payload.verify_runtime_archive(candidate)
        self.assertEqual({p.name for p in path.parent.iterdir()}, before)
        archive = path.parent / "runtime.zip"
        with ZipFile(archive, "a", compression=ZIP_STORED) as z:
            z.writestr(core._zip_info("runtime/unlisted.dll", 1), b"x")
        data = json.loads(path.read_bytes())
        row = next(r for r in data["files"] if r["path"] == "runtime.zip")
        row.update(bytes=archive.stat().st_size, sha256=digest(archive.read_bytes()))
        path.write_bytes(core._json(data))
        candidate = payload.verify_bundle(path, digest(path.read_bytes()))
        with self.assertRaisesRegex(ValueError, "额外"):
            payload.verify_runtime_archive(candidate)
        self.assertEqual({p.name for p in path.parent.iterdir()}, before)

    def test_data_paths_distinct_from_program_and_work_before_creation(self):
        hooks = a119.FakeWindows(self.parent / "desktop.lnk")
        data = self.parent / "application-local-data"
        data.mkdir()
        (data / "recovery").mkdir()
        original = data / "recovery" / "record.json"
        original.write_bytes(b"public recovery record")
        hooks.data_roots = lambda: (data,)
        prospective = data / "new-program"
        with self.assertRaisesRegex(ValueError, "独立"):
            engine._root(prospective, self.workspace, hooks)
        with self.assertRaises(ValueError):
            engine._root(self.root, data / "recovery", hooks)
        self.assertFalse(prospective.exists())
        self.assertEqual(original.read_bytes(), b"public recovery record")
        root, project, created = engine._root(self.root, self.workspace, hooks)
        self.assertFalse(created)
        self.assertTrue(core._independent(root, project))

    def test_large_ledger_has_independent_bounded_size_and_no_validation_bypass(self):
        root = core.Directory.capture(self.root)
        lease = root.path / engine.LEASE
        lease.write_bytes(b"synthetic ledger test")
        key = list(root.key)
        runtime = "a"*64
        prefix = f"runtimes/{runtime}/runtime/Lib/site-packages/synthetic"
        dirs = [p.as_posix() for p in Path(prefix).parents if p.as_posix() != "."] + [prefix]
        rows = [{"path": f"{prefix}/m{i:04d}.py", "bytes": 1, "sha256": "b"*64, "key": key} for i in range(4000)]
        state = {"schema": 1, "identity": "c"*32, "root": key, "workspace": str(self.workspace),
                 "active": "8.4.0", "phase": "installed", "lease": list(core._identity(lease.lstat())),
                 "host_sha": "a"*64, "versions": {"8.4.0": {
                     "package_sha256": "a"*64, "manifest_sha256": "a"*64, "runtime_sha": runtime,
                     "lock_sha": "a"*64, "commit": "a"*40, "tree": "b"*40}},
                 "files": rows, "dirs": [{"path": name, "key": key} for name in dirs],
                 "shortcut": None}
        self.assertGreater(len(core._json(state)), core.MAX_META)
        engine._record(root, state, None)
        recovered, raw, stamp = engine._entry_state(root)
        self.assertEqual(recovered, state)
        with patch.object(engine, "MAX_STATE", len(raw)-1):
            with self.assertRaisesRegex(ValueError, "上限"):
                engine._record(root, state, (raw, stamp))
        self.assertEqual(engine._entry_state(root)[1], raw)
        # A readable ledger cannot substitute for actual files and ownership.
        with self.assertRaises((ValueError, OSError)):
            engine._verify_rows(root, recovered)

    def test_installed_diagnostic_is_readonly_no_native_claim_and_redacts(self):
        hooks = a119.FakeWindows(self.parent / "desktop.lnk")
        definition = self.make_bundle("8.5.0")
        engine.install(payload.verify_bundle(*definition), self.root, self.workspace, False,
                       hooks=hooks, confirmed=True)
        ledger = (self.root / engine.STATE).read_bytes()
        report = reviewer.installed_status(self.root, self.workspace, hooks=hooks)
        self.assertEqual(report["status"], "registered_files_match")
        self.assertFalse(report["launch_ready"])
        self.assertNotIn(str(self.workspace), json.dumps(report))
        self.assertEqual((self.root / engine.STATE).read_bytes(), ledger)
        self.assertEqual(self.work_state(), self.witness)
        hooks.registry["DisplayVersion"] = ("foreign", 1)
        with self.assertRaisesRegex(ValueError, "登记不符"):
            reviewer.installed_status(self.root, self.workspace, hooks=hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), ledger)
