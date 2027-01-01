"""A119 local synthetic acceptance. No real setup compilation or private inputs.

The fake OS hooks model registry/shortcut and process outcomes. All package and
runtime bytes are generated or copied inside a disposable public test fixture.
"""
import importlib.util
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZIP_STORED

import test_s33_windows_candidate as s33

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "a119_candidate.py"
spec = importlib.util.spec_from_file_location("test_a119_installer", SCRIPT)
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)
payload = engine.payload
core = payload.core


class FakeWindows:
    def __init__(self, location):
        self.location = location
        self.registry = None
        self.refuse = False
        self.block = None

    def system(self, target):
        if self.refuse:
            raise core.CandidateError("WINDOWS_REQUIRED", "synthetic unsupported system")

    def reg(self):
        return self.registry.copy() if self.registry else None

    def register(self, expected, after):
        if self.reg() != expected:
            raise core.CandidateError("REGISTRY_CONFLICT", "synthetic conflict")
        self.registry = after.copy() if after else None

    def desktop(self):
        return self.location

    def shortcut(self, native, target, workspace, output):
        output.write_bytes((str(target) + "\n" + str(workspace)).encode("utf-8"))

    def delete_file(self, path, row, *, preflight=False):
        if self.block == path:
            raise core.CandidateError("INSTALL_BUSY", "synthetic in-use file")
        payload.validate_file(path, row, identity=row["key"])
        if not preflight:
            path.unlink()


class WizardLanguageTests(unittest.TestCase):
    def test_active_wizard_pages_override_english_defaults(self):
        source = Path(__file__).resolve().parents[1] / "installer" / "setup.iss"
        text = source.read_text(encoding="utf-8-sig")
        section = text.split("[Messages]", 1)[1].split("[Files]", 1)[0]
        messages = dict(line.split("=", 1) for line in section.splitlines() if "=" in line)
        for key in ("ButtonWizardBrowse", "BrowseDialogTitle", "BrowseDialogLabel",
                    "ReadyLabel1", "ReadyLabel2a", "ReadyLabel2b",
                    "WizardPreparing", "PreparingDesc", "InstallingLabel", "FinishedLabelNoIcons",
                    "ClickFinish", "FinishedLabel", "ExitSetupMessage"):
            with self.subTest(key=key):
                self.assertRegex(messages.get(key, ""), r"[一-鿿]")
        self.assertNotIn("NameAndVersion", messages)
        self.assertIn("AppVerName=森鑫墨琢 SenxinCraft 版本 {#ProductVersion}", text.split("[Messages]", 1)[0])


class InstalledCandidateTests(unittest.TestCase):
    setUp = s33.WindowsCandidateTests.setUp
    source = s33.WindowsCandidateTests.source
    work_state = s33.WindowsCandidateTests.work_state
    runtime = s33.WindowsCandidateTests.runtime

    def make_bundle(self, version, *, name=None, changed=False, wrong_arch=False):
        src = self.source(version, marker="changed" if changed else "regular")
        lock = (src / "requirements.lock").read_bytes()
        bundle = self.parent / (name or f"安装材料 {version}")
        bundle.mkdir()
        core.build_package(src, bundle / "candidate.zip")
        cache = getattr(self, "_runtime_cache", {})
        self._runtime_cache = cache
        if lock not in cache:
            cache[lock] = self.runtime(name or version, lock)
        rt, manifest, fingerprint = cache[lock]
        (bundle / "runtime-manifest.json").write_bytes(manifest.read_bytes())
        rows = json.loads(manifest.read_bytes())["files"]
        with ZipFile(bundle / "runtime.zip", "w", compression=ZIP_STORED) as z:
            for row in rows:
                name_in_zip = "runtime/" + row["path"]
                raw = (rt / row["path"]).read_bytes()
                z.writestr(core._zip_info(name_in_zip, len(raw)), raw)
        host = bundle / "bootstrap"
        host.mkdir()
        for file in sorted(payload.REQUIRED_HOST | {"_asyncio.pyd"}):
            content = s33.x64_pe(0x14c if wrong_arch and file == "EngravingMCP.exe" else 0x8664) \
                if file.endswith((".exe", ".dll", ".pyd")) else b"public synthetic host"
            (host / file).write_bytes(content)
        def row(p):
            raw = p.read_bytes()
            return {"path": p.name, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}
        data = {"schema": 1, "project": core.PROJECT, "version": version,
                "commit": "a" * 40, "tree": "b" * 40,
                "host": [row(p) for p in sorted(host.iterdir(), key=lambda p: p.name)],
                "files": [row(bundle / p) for p in sorted(payload.BUNDLE_FILES)]}
        raw = core._json(data)
        path = bundle / "bundle.json"
        path.write_bytes(raw)
        return path, sha256(raw).hexdigest()

    def platform(self):
        return FakeWindows(self.parent / "测试桌面.lnk")

    def install(self, definition, hooks, *, desktop=True, confirmed=True):
        result = payload.verify_bundle(*definition)
        return engine.install(result, self.root, self.workspace, desktop, hooks=hooks, confirmed=confirmed)

    def state(self):
        return core._read_json((self.root / engine.STATE).read_bytes())

    def test_install_upgrade_single_binding_rollback_and_registered_uninstall(self):
        old = self.make_bundle("2.0.0")
        new = self.make_bundle("2.0.1")
        hooks = self.platform()
        first = self.install(old, hooks)
        self.assertEqual(first["version"], "2.0.0")
        self.assertTrue(hooks.desktop().exists())
        self.assertEqual(hooks.reg()["DisplayVersion"][0], "2.0.0")
        self.assertTrue((self.root / "bin" / "EngravingWorkbench.exe").exists())
        self.assertTrue((self.root / "bin" / "EngravingMCP.exe").exists())
        self.install(new, hooks)
        state = self.state()
        self.assertEqual(state["active"], "2.0.1")
        self.assertEqual(set(state["versions"]), {"2.0.0", "2.0.1"})
        self.assertEqual(state["versions"]["2.0.0"]["runtime_sha"], state["versions"]["2.0.1"]["runtime_sha"])
        engine.rollback(self.root, "2.0.0", confirmed=True, hooks=hooks)
        self.assertEqual(self.state()["active"], "2.0.0")
        self.assertEqual(hooks.reg()["DisplayVersion"][0], "2.0.0")
        unknown = self.root / "用户自留.txt"
        unknown.write_bytes(b"not registered by installer")
        answer = engine.uninstall(self.root, confirmed=True, hooks=hooks)
        self.assertEqual(answer["status"], "uninstalled")
        self.assertTrue(answer["unknown_files_preserved"])
        self.assertEqual(list(self.root.iterdir()), [unknown])
        self.assertFalse(hooks.desktop().exists())
        self.assertIsNone(hooks.reg())
        self.assertEqual(self.work_state(), self.witness)
        unknown.unlink()
        self.install(old, hooks, desktop=False)
        self.assertFalse(hooks.desktop().exists())

    def test_refuse_unknown_directory_and_workspace_overlap_or_cancel(self):
        old = self.make_bundle("2.1.0")
        hooks = self.platform()
        with self.assertRaisesRegex(core.CandidateError, "尚未明确"):
            self.install(old, hooks, confirmed=False)
        self.assertEqual(list(self.root.iterdir()), [])
        sentinel = self.root / "unknown.txt"
        sentinel.write_bytes(b"preserve")
        with self.assertRaises(core.CandidateError):
            self.install(old, hooks)
        self.assertEqual(sentinel.read_bytes(), b"preserve")
        sentinel.unlink()
        with self.assertRaises(core.CandidateError):
            engine.install(payload.verify_bundle(*old), self.workspace, self.workspace, False,
                           hooks=hooks, confirmed=True)
        hooks.refuse = True
        with self.assertRaises(core.CandidateError):
            self.install(old, hooks)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.work_state(), self.witness)

    def test_same_version_different_source_or_host_never_overwrite(self):
        hooks = self.platform()
        old = self.make_bundle("2.2.0")
        self.install(old, hooks)
        before = (self.root / engine.STATE).read_bytes()
        foreign = self.make_bundle("2.2.0", name="不同 同版本", changed=True)
        with self.assertRaises(core.CandidateError):
            self.install(foreign, hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        bad = self.make_bundle("2.2.1", name="错误架构", wrong_arch=True)
        with self.assertRaises(core.CandidateError):
            payload.verify_bundle(*bad)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        self.assertEqual(self.work_state(), self.witness)

    def test_missing_extra_and_changed_resource_rejected_before_install(self):
        definition = self.make_bundle("2.3.0")
        raw = definition[0].parent / "bootstrap" / "EngravingMCP.exe"
        original = raw.read_bytes()
        raw.write_bytes(b"not a PE")
        with self.assertRaises(core.CandidateError):
            payload.verify_bundle(*definition)
        raw.write_bytes(original)
        unknown = raw.parent / "outside.dll"
        unknown.write_bytes(b"preexisting unapproved data")
        with self.assertRaises(core.CandidateError):
            payload.verify_bundle(*definition)
        unknown.unlink()
        raw.unlink()
        with self.assertRaises((core.CandidateError, OSError)):
            payload.verify_bundle(*definition)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_registry_or_late_activation_keeps_previous_version(self):
        hooks = self.platform()
        a = self.make_bundle("2.4.0")
        b = self.make_bundle("2.4.1")
        self.install(a, hooks)
        before = (self.root / engine.STATE).read_bytes()
        original = hooks.reg()
        with patch.object(engine, "_record", side_effect=OSError("synthetic final state failure")):
            with self.assertRaises(OSError):
                self.install(b, hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        self.assertEqual(hooks.reg(), original)
        self.assertFalse((self.root / "managed/versions/2.4.1").exists())
        self.assertEqual(self.work_state(), self.witness)

    def test_current_lease_blocks_upgrade_and_uninstall(self):
        hooks = self.platform()
        a = self.make_bundle("2.5.0")
        b = self.make_bundle("2.5.1")
        self.install(a, hooks)
        before = (self.root / engine.STATE).read_bytes()
        with engine.locks.lease(self.root / engine.LEASE):
            with self.assertRaises(engine.locks.LeaseError):
                self.install(b, hooks)
            with self.assertRaises(engine.locks.LeaseError):
                engine.uninstall(self.root, confirmed=True, hooks=hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        self.assertEqual(self.work_state(), self.witness)

    def test_modified_or_occupied_file_refuses_uninstall_before_removal(self):
        hooks = self.platform()
        a = self.make_bundle("2.6.0")
        self.install(a, hooks)
        before = (self.root / engine.STATE).read_bytes()
        blocked = self.root / "managed/versions/2.6.0/src/engraving/desktop.py"
        hooks.block = blocked
        with self.assertRaises(core.CandidateError):
            engine.uninstall(self.root, confirmed=True, hooks=hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        hooks.block = None
        blocked.write_bytes(b"unknown changed file")
        with self.assertRaises(core.CandidateError):
            engine.uninstall(self.root, confirmed=True, hooks=hooks)
        self.assertEqual(blocked.read_bytes(), b"unknown changed file")
        self.assertIsNotNone(hooks.reg())
        self.assertEqual(self.work_state(), self.witness)

    def test_actual_launch_argument_construction_is_bound_and_no_shell(self):
        hooks = self.platform()
        self.install(self.make_bundle("2.7.0"), hooks)
        observed = []
        def fake_spawn(argv, **kwargs):
            observed.append((argv, kwargs))
            return SimpleNamespace(wait=lambda: 0)
        for mode in ("desktop", "mcp"):
            self.assertEqual(engine.launch(self.root, mode, str(self.workspace), spawn=fake_spawn), 0)
        desktop, mcp = observed
        self.assertEqual(desktop[0][0], mcp[0][0])
        self.assertEqual(desktop[0][-1], mcp[0][-1])  # exact source/runtime build identity
        self.assertIn("engraving.desktop", desktop[0])
        self.assertIn("engraving.mcp_bridge", mcp[0])
        self.assertNotIn("stdin", desktop[1])
        self.assertNotIn("stdout", desktop[1])
        self.assertNotIn("stderr", desktop[1])
        self.assertIs(mcp[1]["stdin"], sys.stdin)
        self.assertIs(mcp[1]["stdout"], sys.stdout)
        self.assertIs(mcp[1]["stderr"], sys.stderr)
        for argv, kw in observed:
            self.assertEqual(argv[1:5], ["-I", "-S", "-B", "-X"])
            self.assertFalse(kw["shell"])
            self.assertNotIn("PYTHONPATH", kw["env"])
            self.assertIn("2.7.0", str(kw["cwd"]))
        config = engine.configuration(self.root, self.workspace)
        self.assertIn("EngravingMCP.exe", config)
        self.assertIn("--workspace", config)
        self.assertNotIn(".venv", config)
        self.assertEqual(self.work_state(), self.witness)

    def test_uninstall_only_dispatched_after_explicit_confirmation(self):
        hooks = self.platform()
        self.install(self.make_bundle("2.8.0"), hooks)
        before = (self.root / engine.STATE).read_bytes()
        with self.assertRaises(core.CandidateError):
            engine.uninstall(self.root, hooks=hooks)
        self.assertEqual((self.root / engine.STATE).read_bytes(), before)
        self.assertEqual(self.work_state(), self.witness)

    def test_bound_still_rejects_runtime_ledger_key_or_content_tampering(self):
        hooks = self.platform()
        self.install(self.make_bundle("2.8.1"), hooks)
        state = self.state()
        rt_sha = state["versions"]["2.8.1"]["runtime_sha"]
        target_rel = f"runtimes/{rt_sha}/runtime/python.exe"
        tampered = json.loads((self.root / engine.STATE).read_bytes())
        row = next(r for r in tampered["files"] if r["path"] == target_rel)
        row["key"] = [row["key"][0], row["key"][1] + 1, row["key"][2]]
        (self.root / engine.STATE).write_bytes(core._json(tampered))
        with self.assertRaises(core.CandidateError) as err:
            engine.configuration(self.root, self.workspace)
        self.assertEqual(err.exception.code, "INSTALL_CHANGED")

    def test_mcp_launch_preserves_redirected_stdio_with_create_no_window(self):
        if os.name != "nt":
            self.skipTest("Windows CREATE_NO_WINDOW stdio forwarding check")
        import subprocess
        child = "import sys; line = sys.stdin.readline(); sys.stdout.write('ECHO:' + line); sys.stdout.flush()"
        middle = (
            "import subprocess, sys; "
            f"p = subprocess.Popen([sys.executable, '-c', {child!r}], "
            "stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr, "
            "creationflags=subprocess.CREATE_NO_WINDOW); "
            "raise SystemExit(p.wait())"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", middle],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        out, err = proc.communicate(b"PING\n", timeout=15)
        self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
        self.assertEqual(out.strip(), b"ECHO:PING")


class BuildBoundRequestTests(unittest.TestCase):
    def test_new_installed_envelope_mismatch_never_dispatches(self):
        from engraving.local_ipc import LocalCommandServer
        commands = SimpleNamespace(call_local=Mock(return_value={"result": "synthetic"}))
        fake = SimpleNamespace(commands=commands, workspace=Path("synthetic"), _installed_build="a" * 64)
        ordinary = {"tool": "get_document", "arguments": {}}
        for value in (ordinary, ordinary | {"installed_build": "b" * 64},
                      ordinary | {"installed_build": r"D:\synthetic-private\never-display"}):
            response = LocalCommandServer._execute(fake, json.dumps(value).encode())
            self.assertEqual(response["error"]["code"], "BUILD_MISMATCH")
            self.assertNotIn("synthetic-private", str(response))
        commands.call_local.assert_not_called()
        ok = LocalCommandServer._execute(fake, json.dumps(ordinary | {"installed_build": "a"*64}).encode())
        self.assertTrue(ok["ok"])
        commands.call_local.assert_called_once_with("get_document", {}, fake.workspace)
        fake._installed_build = None
        self.assertTrue(LocalCommandServer._execute(fake, json.dumps(ordinary).encode())["ok"])
        bad = LocalCommandServer._execute(fake, json.dumps(ordinary | {"installed_build": "a"*64}).encode())
        self.assertEqual(bad["error"]["code"], "BUILD_MISMATCH")
