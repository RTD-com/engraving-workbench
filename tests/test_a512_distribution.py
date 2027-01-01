"""A512 local synthetic regression code. No real third-party package or installer."""
from contextlib import redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZIP_STORED

import test_a509_distribution as prior
import test_s33_offline_runtime as offline

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "a512_distribution.py"
spec = importlib.util.spec_from_file_location("_a512_distribution_under_test", SCRIPT)
auditor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = auditor
spec.loader.exec_module(auditor)
core, payload, win = auditor.core, auditor.payload, auditor.win
digest = prior.digest
SECRET = "synthetic-A512-private-token-A45782"
PRIVATE = r"D:\Private\client-name\confidential.cad.json"


def item(state="verified"):
    return {"state": state, "record_sha256": "a" * 64 if state == "verified" else None}


class LicenseEvidenceTests(unittest.TestCase):
    def evidence(self, headers, files=None):
        info = auditor.builder._wheel_name("attrs-26.1.0-py3-none-any.whl", {"attrs": "26.1.0"})
        prefix = win.SITE + "/" + info.info
        raw = ("Name: attrs\nVersion: 26.1.0\n" + headers + "\n").encode()
        members = {prefix + "/METADATA": (len(raw), digest(raw))}
        for name, value in (files or {}).items():
            members[prefix + "/" + name] = len(value), digest(value)
        return auditor._wheel_notice_evidence(info, raw, members)

    def test_declared_notice_identity_and_opaque_license_expression(self):
        evidence = self.evidence("Metadata-Version: 2.4\nLicense-Expression: MIT OR Apache-2.0\n"
                                 "License-File: upstream/terms.txt\n",
                                 {"licenses/upstream/terms.txt": b"synthetic terms",
                                  "licenses/other/LICENSE": b"synthetic additional notice"})
        self.assertEqual((evidence["declaration"], evidence["declared_notice_count"]),
                         ("expression_present", 1))
        self.assertEqual(len(evidence["notices"]), 2)
        self.assertEqual({r["sha256"] for r in evidence["notices"]},
                         {digest(b"synthetic terms"), digest(b"synthetic additional notice")})
        self.assertEqual(evidence["legal_right"], "not_verified_by_tool")
        self.assertNotIn("MIT", json.dumps(evidence))
        self.assertNotIn("upstream/terms.txt", json.dumps(evidence))

    def test_missing_ambiguous_and_traversal_notice_fields_refuse(self):
        for fields, files in (
            ("License-File: LICENSE\n", {}),
            ("License-File: ../LICENSE\n", {}),
            ("License-File: D:/secret.txt\n", {}),
            ("License-File: /secret.txt\n", {}),
            ("License-File: LICENSE\nLicense-File: license\n", {"licenses/LICENSE": b"a"}),
            ("License-Expression: MIT\nLicense-Expression: GPL-3.0-only\n", {}),
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.evidence("Metadata-Version: 2.4\n" + fields, files)
        with self.assertRaises(ValueError):
            self.evidence("Metadata-Version: 2.3\nLicense-File: LICENSE\n",
                          {"LICENSE": b"one", "licenses/LICENSE": b"two"})

    def test_legacy_and_unknown_metadata_remain_unauthorized_and_private(self):
        metadata = self.evidence("Metadata-Version: 2.3\nLicense: " + SECRET + "\n",
                                 {"NOTICE.txt": b"local synthetic notice"})
        self.assertEqual(metadata["declaration"], "legacy_metadata")
        self.assertEqual(metadata["legal_right"], "not_verified_by_tool")
        self.assertNotIn(SECRET, json.dumps(metadata))
        self.assertEqual(self.evidence("Metadata-Version: 2.1\n")["declaration"], "absent")
        conflict = self.evidence("Metadata-Version: 2.4\nLicense: " + SECRET +
                                 "\nLicense-Expression: GPL-3.0-only WITH Classpath-Exception-2.0\n")
        self.assertEqual(conflict["declaration"], "conflicting_or_legacy_fields")

    def test_readback_refuses_extra_origin_and_generated_record_difference(self):
        stage = auditor.RuntimeReadback({"Lib/site-packages/attrs-1.dist-info/RECORD": (1, digest(b"a"))})
        with self.assertRaises(ValueError):
            stage.generated("runtime/Lib/site-packages/attrs-1.dist-info/RECORD", b"b")
        with self.assertRaises(ValueError):
            stage.generated("runtime/Lib/site-packages/unknown.py", b"b")
        with self.assertRaises(ValueError):
            stage.finish()

    def test_cli_refusal_never_reflects_raw_path_or_error(self):
        out = io.StringIO()
        with patch.object(auditor, "collect", side_effect=core.CandidateError(SECRET, PRIVATE)), redirect_stdout(out):
            code = auditor.main(["inventory", "--source", PRIVATE, "--commit", SECRET, "--tree", SECRET,
                                 "--bundle", PRIVATE, "--bundle-sha", SECRET, "--inputs", PRIVATE, "--inputs-sha", SECRET])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out.getvalue())["release_authorized"])
        self.assertNotIn(SECRET, out.getvalue())
        self.assertNotIn("client-name", out.getvalue())


class DistributionRoundtrip(unittest.TestCase):
    setUp = offline.OfflineRuntimeTests.setUp
    source = offline.OfflineRuntimeTests.source
    work_state = offline.OfflineRuntimeTests.work_state
    artifacts = offline.OfflineRuntimeTests.artifacts
    wheel = offline.OfflineRuntimeTests.wheel
    index = offline.OfflineRuntimeTests.index

    def prepared(self):
        src = self.source("8.12.0")
        icon = (SCRIPT.parents[1] / core.ICON).read_bytes()
        (src / core.ICON).write_bytes(icon)
        (src / ".gitignore").write_text(".env\n*.cad.json\n", encoding="utf-8")
        lock = (src / "requirements.lock").read_bytes()
        package = self.parent / "synthetic-candidate.zip"
        core.build_package(src, package)
        package_id = digest(package.read_bytes())
        folder, embedded, wheels = self.artifacts((package, package_id, lock))
        wheels["attrs"] = self.wheel(folder, "attrs", "26.1.0",
                                     metadata_extra="License: " + SECRET + "\nLicense-File: LICENSE.txt\n",
                                     members={"{info}/LICENSE.txt": b"synthetic public license text"})
        index, index_sha = self.index(folder, embedded, wheels)
        root = SCRIPT.parent.parent
        for name in auditor.freeze.HOST_SCRIPTS | auditor.freeze.BUILD_TEMPLATES:
            target = src / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((root / name).read_bytes())
        target = src / auditor.freeze.INPUT_INDEX
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(index.read_bytes())
        prior.git(src, "init")
        prior.git(src, "add", ".")
        prior.git(src, "commit", "-m", "public A512 synthetic audit fixture")
        commit, tree = prior.git(src, "rev-parse", "HEAD"), prior.git(src, "rev-parse", "HEAD^{tree}")
        # The test builds only deliberately non-runnable synthetic bytes using
        # the actual existing offline S33 and A119 definitions. No dependency
        # is imported/executed and no native Setup compiler is invoked.
        runtime = self.parent / "synthetic-runtime"
        report = auditor.builder.build_runtime(package, package_id, index, index_sha, runtime)
        self.assertEqual(report["status"], "runtime_built")
        install = auditor._sibling("build_a119_installer")
        stage = self.parent / "synthetic-seal"
        prep = install.prepare(src, commit, runtime / "runtime", runtime / "runtime-manifest.json",
                               report["runtime_sha256"], index, index_sha, stage)
        self.assertEqual((stage / "app.ico").read_bytes(), icon)
        launcher = self.parent / "synthetic-launcher.exe"
        launcher.write_bytes(offline.base.x64_pe())
        seal = install.seal(stage, prep["prepare_sha256"], launcher, digest(launcher.read_bytes()))
        setup_name = "EngravingWorkbench-Setup-8.12.0-win-x64.exe"
        fake_setup = bytearray(offline.base.x64_pe())
        struct.pack_into("<H", fake_setup, 64+22, 2)
        paths = []
        for name in ("approved", "download"):
            folder = self.parent / name
            folder.mkdir()
            file = folder / setup_name
            file.write_bytes(fake_setup)
            paths.append(file)
        return [src, commit, tree, stage / "bundle.json", seal["bundle_sha256"], index, index_sha,
                paths[0], digest(fake_setup), paths[1]]

    def records(self, result):
        identity = result["identity"]
        a509 = {"schema": 1, "identity": identity, "source": item(), "setup_payload": item(),
                "a118": item(), "signature": item() | {"publisher_cert_sha256": "d" * 64,
                                                      "timestamp_state": "verified"},
                "windows11": item() | {"architecture": "x64", "build": 26100,
                                       "checks": dict.fromkeys(auditor.a509.T11, "passed")}}
        a512 = {"schema": 1, "identity": identity, "inventory_sha256": result["inventory_sha256"],
                "components": [{"component": row["component"], "archive_sha256": row["archive_sha256"],
                                "evidence_sha256": row["evidence_sha256"],
                                **{key: item() for key in auditor.COMPONENT_ITEMS}}
                               for row in result["components"]],
                "reviews": {key: item() for key in auditor.REVIEW_ITEMS}}
        one, two = self.parent / "local-review-509.json", self.parent / "local-review-512.json"
        one.write_bytes(core._json(a509))
        two.write_bytes(core._json(a512))
        return [one, digest(one.read_bytes()), two, digest(two.read_bytes())], a512

    def test_real_synthetic_source_notice_and_runtime_review_no_implicit_distribution(self):
        args = self.prepared()
        result = auditor.collect(*args[:7])
        self.assertEqual(result["status"], "inventory_only")
        self.assertEqual(len(result["components"]), 40)
        self.assertTrue(result["runtime_origin_members_match"])
        self.assertFalse(result["release_authorized"])
        attrs = next(row for row in result["components"] if row["component"] == "wheel:attrs")
        self.assertEqual(attrs["declaration"], "legacy_metadata")
        self.assertIn(digest(b"synthetic public license text"), {n["sha256"] for n in attrs["notices"]})
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertNotIn(str(self.parent), json.dumps(result))
        missing = auditor.review(*args)
        self.assertEqual(missing["status"], "blocked_pending_review")
        self.assertIn("qt_library_replacement_and_seal", missing["blockers"])
        self.assertIn("wheel:attrs:distribution_right", missing["blockers"])
        record_args, values = self.records(missing)
        ready = auditor.review(*args, *record_args)
        self.assertEqual(ready["status"], "records_complete_only")
        self.assertFalse(ready["release_authorized"])
        self.assertFalse(ready["native_execution_by_this_tool"])
        self.assertEqual(ready["legal_right"], "local_records_only_not_verified_by_tool")
        values["reviews"]["qt_library_replacement_and_seal"] = item("pending")
        record_args[2].write_bytes(core._json(values))
        pending = auditor.review(*args, *record_args[:3], digest(record_args[2].read_bytes()))
        self.assertEqual(pending["status"], "blocked_pending_review")
        self.assertIn("qt_library_replacement_and_seal", pending["blockers"])
        self.assertEqual(self.work_state(), self.witness)

    def test_resealed_extra_runtime_member_and_notice_byte_replacement_refuse(self):
        args = self.prepared()
        bundle = args[3].parent
        original = payload.verify_bundle(args[3], args[4])
        manifest_path = bundle / "runtime-manifest.json"
        runtime_path = bundle / "runtime.zip"
        zip_data = runtime_path.read_bytes()
        manifest_data = manifest_path.read_bytes()
        bundle_data = args[3].read_bytes()
        for change in ("extra", "notice"):
            with self.subTest(change=change):
                with ZipFile(io.BytesIO(zip_data)) as archive:
                    entries = {name.removeprefix("runtime/"): archive.read(name) for name in archive.namelist()}
                if change == "extra":
                    entries["Lib/site-packages/unapproved_payload.py"] = SECRET.encode()
                else:
                    name = next(name for name in entries if "attrs-" in name and name.endswith("/LICENSE.txt"))
                    entries[name] = b"changed authentic notice"
                old_manifest = json.loads(manifest_data)
                old_manifest["files"] = [{"path": name, "bytes": len(raw), "sha256": digest(raw)}
                                         for name, raw in sorted(entries.items())]
                manifest_path.write_bytes(core._json(old_manifest))
                with ZipFile(runtime_path, "w", compression=ZIP_STORED) as archive:
                    for name, raw in sorted(entries.items()):
                        archive.writestr(core._zip_info("runtime/" + name, len(raw)), raw)
                altered = json.loads(bundle_data)
                for row in altered["files"]:
                    raw = (bundle / row["path"]).read_bytes()
                    row.update(bytes=len(raw), sha256=digest(raw))
                args[3].write_bytes(core._json(altered))
                new_args = [*args[:4], digest(args[3].read_bytes()), *args[5:7]]
                # Self-consistent resource hashes alone do not trace a new
                # member/notice to the actual source wheel.
                with self.assertRaises(ValueError) as error:
                    auditor.collect(*new_args)
                self.assertEqual(error.exception.code, "A512_RUNTIME_SOURCE")
        args[3].write_bytes(bundle_data)
        manifest_path.write_bytes(manifest_data)
        runtime_path.write_bytes(zip_data)
        self.assertEqual(payload.verify_bundle(args[3], args[4]).data, original.data)
        self.assertEqual(self.work_state(), self.witness)

    def test_stale_partial_or_supplemental_review_is_not_a_license_pass(self):
        args = self.prepared()
        missing = auditor.review(*args)
        record_args, values = self.records(missing)
        path = record_args[2]
        for mutation in ("old_inventory", "missing_component", "wrong_archive", "unverified",
                         "foreign_free_text"):
            with self.subTest(mutation=mutation):
                bad = deepcopy(values)
                if mutation == "old_inventory":
                    bad["inventory_sha256"] = "b" * 64
                elif mutation == "missing_component":
                    bad["components"].pop()
                elif mutation == "wrong_archive":
                    bad["components"][0]["archive_sha256"] = "c" * 64
                elif mutation == "unverified":
                    bad["reviews"]["package_exclusions"] = item("failed")
                else:
                    bad["reviews"]["package_exclusions"]["source"] = PRIVATE + SECRET
                path.write_bytes(core._json(bad))
                if mutation == "unverified":
                    self.assertIn("package_exclusions",
                                  auditor.check_record(path, digest(path.read_bytes()), missing["identity"], missing))
                else:
                    with self.assertRaises(ValueError):
                        auditor.check_record(path, digest(path.read_bytes()), missing["identity"], missing)


class PrivacyBoundary(unittest.TestCase):
    def test_current_model_review_is_separate_from_save_and_public_diagnostics(self):
        from tempfile import TemporaryDirectory
        from engraving.commands import Commands, PUBLIC_TOOLS
        from engraving.document import WorkbenchError
        from engraving.help_topics import feedback
        from test_model_suggestion import (ModelSuggestionTests, TOKEN, PROMPT, OFFER, ENDPOINT, MODEL,
                                           approve, completion)
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            transport = Mock(return_value=completion({"task": OFFER}))
            commands = Commands(model_suggestion_transport=transport)
            ModelSuggestionTests.fixture(commands)
            drawing = workspace / "open-design.cad.json"
            commands.save_project_as(drawing, **commands.guard())
            saved = drawing.read_bytes()
            state = ModelSuggestionTests.state(commands)
            at = ModelSuggestionTests.at(commands)
            with patch.dict("os.environ", {"OPENAI_API_KEY": SECRET}, clear=False):
                pending = commands.prepare_model_suggestion(PROMPT, endpoint=ENDPOINT, model=MODEL, **at)
                transport.assert_not_called()
                probe = commands.call_local("get_bridge_status", {}, workspace)
                diag = feedback(WorkbenchError("INVALID_ARGUMENT", PRIVATE+SECRET), "general").diagnostic()
                for forbidden in (SECRET, PRIVATE, TOKEN, pending["review_id"], commands.document.id):
                    self.assertNotIn(forbidden, json.dumps(probe, ensure_ascii=False) + diag)
                self.assertNotIn(SECRET, pending["body_utf8"])
                self.assertNotIn("begin_model_suggestion", PUBLIC_TOOLS)
                self.assertNotIn("send_model_suggestion", PUBLIC_TOOLS)
                commands.cancel_model_suggestion(pending["review_id"], pending["review_hash"])
                with self.assertRaises(WorkbenchError):
                    commands.begin_model_suggestion(**approve(pending))
                transport.assert_not_called()
                fresh = commands.prepare_model_suggestion(PROMPT, endpoint=ENDPOINT, model=MODEL, **at)
                exchange = commands.begin_model_suggestion(**approve(fresh))
                exchange.run()
                answer = commands.finish_model_suggestion(exchange)
                request, headers, _ = transport.call_args.args
                self.assertEqual(request.body, fresh["body_utf8"].encode())
                self.assertEqual(headers, {"Authorization": "Bearer " + TOKEN})
                self.assertEqual(answer["status"], "suggested")
                self.assertEqual(ModelSuggestionTests.state(commands), state)
                self.assertEqual(drawing.read_bytes(), saved)
                for value in (SECRET, TOKEN, "Authorization:", fresh["review_id"]):
                    self.assertNotIn(value.encode(), saved)
                reopened = Commands()
                reopened.open_project(drawing, **reopened.guard())
                self.assertEqual(reopened.document.drawing, commands.document.drawing)
                transport.assert_called_once()
