"""S33 real isolated source-to-runtime CLI with independently authored, non-runnable wheels."""

from base64 import urlsafe_b64encode
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import test_s33_windows_candidate as base


SCRIPT = base.SCRIPT.with_name("build_windows_runtime.py")
spec = spec_from_file_location("test_s33_offline_builder", SCRIPT)
builder = module_from_spec(spec)
sys.modules[spec.name] = builder
spec.loader.exec_module(builder)


def zip_fields(target, fields, *, dirs=(), special=None):
    with ZipFile(target, "w") as archive:
        for path, raw in [*((name + "/", b"") for name in dirs), *fields.items()]:
            info = ZipInfo(path)
            info.create_system = 3
            mode = stat.S_IFDIR if path.endswith("/") else (stat.S_IFLNK if special == path else stat.S_IFREG)
            info.external_attr = (mode | 0o700) << 16
            archive.writestr(info, raw, compress_type=ZIP_DEFLATED)


def raw_record(rows):
    stream = StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    return stream.getvalue().encode()


class OfflineRuntimeTests(unittest.TestCase):
    setUp = base.WindowsCandidateTests.setUp
    work_state = base.WindowsCandidateTests.work_state
    source = base.WindowsCandidateTests.source
    bundle = base.WindowsCandidateTests.bundle
    cli = base.WindowsCandidateTests.cli
    windows_cli = base.WindowsCandidateTests.windows_cli
    args = staticmethod(base.WindowsCandidateTests.args)

    def workspace_files(self):
        self.assertEqual(self.work_state(), self.witness)

    def artifacts(self, package, *, alias="embed", bad_magic=False):
        source = self.parent / "独立来源"
        source.mkdir()
        embedded = source / f"python-3.12.10-{alias}-amd64.zip"
        content = BytesIO()
        magic = b"BAD!" if bad_magic else b"\xcb\r\r\n"  # CPython 3.12 little-endian pyc marker.
        stdlib = {key: magic + b"\x00"*12 + b"not runnable" for key in (
            "encodings/__init__.pyc", "runpy.pyc", "importlib/__init__.pyc")}
        zip_fields(content, stdlib, dirs=("encodings",))
        exe = base.x64_pe()
        zip_fields(embedded, {"LICENSE.txt": b"synthetic Python licence", "python.exe": exe, "pythonw.exe": exe,
                              "python312.dll": exe, "python3.dll": exe, "python312.zip": content.getvalue(),
                              "python312._pth": b"python312.zip\r\n.\r\n# import site\r\n"})
        wheels = {}
        for line in package[2].decode().splitlines():
            name, version = line.split("==")
            wheels[name.replace("_", "-").lower()] = self.wheel(source, name, version)
        return source, embedded, wheels

    def wheel(self, folder, name, version, *, tag=None, metadata_extra="", members=None,
              field_tag=None, record_override=None, special=None, provide=(), path_only=None):
        key = name.lower().replace("-", "_")
        if tag is None:
            tag = {"pywin32": "cp312-cp312-win_amd64", "pyside6": "cp39-abi3-win_amd64"}.get(key, "py3-none-any")
        info, data = f"{key}-{version}.dist-info", f"{key}-{version}.data"
        meta = [f"Metadata-Version: 2.3\nName: {name}\nVersion: {version}\nRequires-Python: >=3.10,<3.13\n"]
        if key == "pyside6":
            meta.append("Requires-Dist: shiboken6 (==6.12.0); python_version >= '3.12' and sys_platform == 'win32'\n")
            meta.append("Requires-Dist: not-a-windows-package; sys_platform == 'linux' or extra == 'dev'\n")
        if key == "anyio":
            meta.extend(("Provides-Extra: docs\n", "Requires-Dist: idna>=3.0; extra == 'docs'\n"))
        meta.extend(f"Provides-Extra: {feature}\n" for feature in provide)
        meta.append(metadata_extra)
        stem = "synth_" + key
        py = {f"{info}/METADATA": ("".join(meta)+"\n").encode(),
              f"{info}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: {'false' if 'win_amd64' in tag else 'true'}\nTag: {field_tag or tag}\n".encode(),
              f"{stem}/__init__.py": b"raise AssertionError('wheel source must not execute during construction')\n"}
        if key == "pyside6":
            for member in base.QT_MODULES:
                py[f"{data}/platlib/{member}"] = base.x64_pe()
        if key == "attrs":
            py[f"{data}/purelib/attrs_optional.py"] = b"Only unpacked into site-packages.\n"
        if key == "pywin32":
            py.update({"pywin32.pth": b"win32\nwin32\\lib\npythonwin\nimport pywin32_bootstrap\n",
                       "win32/lib/pywin32_bootstrap.py": b"raise AssertionError('must not run pywin32 bootstrap')\n",
                       "win32/win32api.pyd": base.x64_pe(), "pythonwin/win32ui.pyd": base.x64_pe(),
                       "pywin32_system32/pythoncom312.dll": base.x64_pe(),
                       "pywin32_system32/pywintypes312.dll": base.x64_pe(),
                       f"{data}/scripts/pywin32_postinstall.py": b"raise AssertionError('never run a postinstall')\n",
                       f"{data}/scripts/pywin32_testall.py": b"raise AssertionError('never run a wheel script')\n",
                       f"{data}/data/PyWin32.chm": b"synthetic external help"})
        if members:
            for member, content in members.items():
                py[member.format(info=info, data=data)] = content
        rows = []
        for filename, raw in py.items():
            encoded = urlsafe_b64encode(sha256(raw).digest()).decode().rstrip("=")
            rows.append((filename, "sha256="+encoded, str(len(raw))))
        rows.append((f"{info}/RECORD", "", ""))
        if record_override:
            rows = record_override(rows)
        py[f"{info}/RECORD"] = raw_record(rows)
        target = path_only or folder / f"{key}-{version}-{tag}.whl"
        zip_fields(target, py, dirs=(stem,), special=special)
        return target

    def index(self, folder, embedded, wheels):
        out = folder / "可信来源.json"
        def row(path):
            return {"path": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
        raw = json.dumps({"schema": 1, "python": row(embedded), "wheels": [row(file) for file in wheels.values()]},
                         ensure_ascii=False).encode()
        out.write_bytes(raw)
        return out, sha256(raw).hexdigest()

    def build(self, package, index, output, *, status="runtime_built", code=None, workspace_cwd=False):
        args = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(SCRIPT), "build", "--package", str(package[0]),
                "--sha256", package[1], "--inputs", str(index[0]), "--inputs-sha256", index[1], "--output", str(output)]
        result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=45,
                                cwd=self.workspace if workspace_cwd else None)
        self.assertEqual(result.returncode, int(status != "runtime_built"), result.stdout+result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["status"], status, actual)
        if code is not None:
            self.assertEqual(actual["code"], code, actual)
        self.workspace_files()
        return actual

    def test_full_real_cli_wheels_locked_mapped_streaming_and_independently_verified(self):
        package = self.bundle("8.9.7")
        folder, embedded, wheels = self.artifacts(package)
        index = self.index(folder, embedded, wheels)
        target, other = self.parent / "验过的 运行库", self.parent / "第二次 运行库"
        (self.workspace / "windows_candidate.py").write_bytes(b"raise AssertionError('cwd not trusted')")
        self.witness = self.work_state()
        one = self.build(package, index, target, workspace_cwd=True)
        two = self.build(package, index, other)
        self.assertEqual(one["runtime_sha256"], two["runtime_sha256"])
        self.assertEqual(one["wheel_count"], len(package[2].splitlines()))
        self.assertEqual(one["python_version"], "3.12.10")
        self.assertEqual({entry.name for entry in target.iterdir()}, {"runtime", "runtime-manifest.json"})
        self.assertEqual(len(one["omitted_pywin32_files"]), 3)
        runtime = target / "runtime"
        manifest = target / "runtime-manifest.json"
        actual = json.loads(manifest.read_bytes())
        self.assertEqual(sha256(manifest.read_bytes()).hexdigest(), one["runtime_sha256"])
        self.assertEqual(sha256(package[2]).hexdigest(), actual["lock_sha256"])
        for entry in actual["files"]:
            raw = (runtime / entry["path"]).read_bytes()
            self.assertEqual((len(raw), sha256(raw).hexdigest()), (entry["bytes"], entry["sha256"]))
        proof = self.windows_cli("check-runtime", bundle=package, runtime=(runtime, manifest, one["runtime_sha256"]))
        self.assertEqual(proof["runtime_sha256"], one["runtime_sha256"])
        site = runtime / "Lib/site-packages"
        records = list(csv.reader(StringIO((site / "pyside6-6.12.0.dist-info/RECORD").read_text())))
        self.assertTrue(set(base.QT_MODULES) <= {item[0] for item in records})
        self.assertFalse(any(".data/" in row[0] or row[0].startswith("../") for row in records))
        self.assertTrue((site / "attrs_optional.py").exists())
        self.assertFalse(any(path.name in ("pywin32_postinstall.py", "PyWin32.chm") for path in runtime.rglob("*")))
        self.assertIn("add_dll_directory", builder.windows.LAUNCH_CODE)
        self.assertNotIn("import pywin32_bootstrap", builder.windows.LAUNCH_CODE)

    def test_wrong_outer_hashes_missing_and_alternative_python_name(self):
        package = self.bundle("8.9.8")
        folder, embed, wheels = self.artifacts(package, alias="embeddable")
        index = self.index(folder, embed, wheels)
        first = self.parent / "other acceptable name"
        self.build(package, index, first)
        destination = self.parent / "no runtime"
        self.build(package, (index[0], "4"*64), destination, status="refused", code="INPUT_MANIFEST_SHA_MISMATCH")
        missing = dict(wheels)
        missing.pop("attrs")
        self.build(package, self.index(folder, embed, missing), destination, status="refused", code="WHEEL_LOCK_MISMATCH")
        index = self.index(folder, embed, wheels)
        embed.write_bytes(embed.read_bytes()+b"wrong bytes with valid old manifest")
        self.build(package, index, destination, status="refused", code="INPUT_SHA_MISMATCH")
        self.assertFalse(destination.exists())
        self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))

    def test_validly_rehashed_record_path_aliases_data_and_abi_fail(self):
        package = self.bundle("8.9.9")
        folder, embed, wheels = self.artifacts(package)
        selected = wheels["attrs"]
        target = self.parent / "refused"
        cases = (
            ({"record_override": lambda rows: [(k, "sha256="+"a"*43 if i == 2 else h, s)
                                                for i, (k, h, s) in enumerate(rows)]}, "WHEEL_RECORD_MISMATCH"),
            ({"record_override": lambda rows: rows+[("../outer.txt", "sha256="+"a"*43, "1")]}, "INVALID_WHEEL_RECORD"),
            ({"members": {"payload/a.py": b"a", "Payload/b.py": b"b"}}, "INVALID_ARCHIVE_MEMBER"),
            ({"members": {"win/CON.txt": b"redirected alias"}}, "INVALID_ARCHIVE_MEMBER"),
            ({"members": {"linked.py": b"payload"}, "special": "linked.py"}, "INVALID_ARCHIVE_MEMBER"),
            ({"members": {"{data}/headers/marker.h": b"unknown scheme"}}, "UNSUPPORTED_WHEEL_LAYOUT"),
            ({"members": {"sitecustomize.py": b"do not accept"},}, "UNSUPPORTED_WHEEL_LAYOUT"),
            ({"field_tag": "cp312-none-win_amd64"}, "INVALID_WHEEL_METADATA"),
            ({"tag": "cp313-cp313-win_amd64"}, "INVALID_WHEEL_TAG"),
            ({"tag": "cp312-cp312-win_arm64"}, "INVALID_WHEEL_TAG"),
        )
        for arguments, code in cases:
            with self.subTest(code=code, keys=tuple(arguments)):
                bad = self.wheel(folder, "attrs", "26.1.0", **arguments)
                self.build(package, self.index(folder, embed, wheels | {"attrs": bad}), target, status="refused", code=code)
                self.assertFalse(target.exists())
        self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))
        self.assertEqual(wheels["attrs"], selected)

    def test_dependency_closure_and_requested_extras_verified_not_assumed(self):
        package = self.bundle("9.0.1")
        folder, embed, wheels = self.artifacts(package)
        target = self.parent / "refused dependency"
        for metadata in ("Requires-Dist: unavailable-exact>=2; os_name == 'nt'\n",
                         "Requires-Dist: anyio[docs]>=1\nRequires-Dist: idna==0.1\n",
                         "Requires-Dist: anyio[unsupported]>=1\n",
                         "Requires-Dist: idna; platform_version >= '10.0'\n"):
            with self.subTest(condition=metadata):
                self.wheel(folder, "attrs", "26.1.0", metadata_extra=metadata)
                self.build(package, self.index(folder, embed, wheels), target, status="refused", code="WHEEL_DEPENDENCIES_UNPROVEN")
                self.assertFalse(target.exists())
        self.wheel(folder, "attrs", "26.1.0", metadata_extra="Requires-Dist: anyio[docs]>=1; sys_platform == 'win32'\n")
        self.build(package, self.index(folder, embed, wheels), target)

    def test_atomic_collision_and_post_publish_tamper_have_distinct_results(self):
        package = self.bundle("9.0.2")
        folder, embed, wheels = self.artifacts(package)
        index = self.index(folder, embed, wheels)
        target = self.parent / "原子竞争"
        real_install = builder._new_directory

        def concurrent(source, destination):
            destination.mkdir()
            (destination / "other.txt").write_bytes(b"not owned by builder")
            return real_install(source, destination)
        with patch.object(builder, "_new_directory", side_effect=concurrent):
            with self.assertRaises(FileExistsError):
                builder.build_runtime(package[0], package[1], *index, target)
        self.assertEqual((target / "other.txt").read_bytes(), b"not owned by builder")
        self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))

        after = self.parent / "发布后变化"
        def late_replace(source, destination):
            real_install(source, destination)
            (destination / "runtime" / "python.exe").write_bytes(base.x64_pe(0xAA64))
            (destination / "foreign.txt").write_bytes(b"never remove a placed output")
        with patch.object(builder, "_new_directory", side_effect=late_replace):
            outcome = builder.build_runtime(package[0], package[1], *index, after)
        self.assertEqual(outcome["status"], "runtime_placed_unverified")
        self.assertIsNone(outcome["runtime_sha256"])
        self.assertEqual((after / "foreign.txt").read_bytes(), b"never remove a placed output")
        self.assertTrue((after / "runtime-manifest.json").is_file())
        self.workspace_files()

    def test_wrong_stdlib_magic_defective_pywin32_and_runtime_recheck_block(self):
        package = self.bundle("9.0.3")
        folder, embed, wheels = self.artifacts(package, bad_magic=True)
        target = self.parent / "no bad runtime"
        self.build(package, self.index(folder, embed, wheels), target, status="refused", code="INVALID_EMBED_STDLIB")
        # Repair just the CPython side, while still making all outer hashes valid.
        real = embed.with_name("python-3.12.10-embeddable-amd64.zip")
        nested = BytesIO()
        zip_fields(nested, {name: b"\xcb\r\r\n"+b"\x00"*12 for name in (
            "encodings/__init__.pyc", "runpy.pyc", "importlib/__init__.pyc")})
        with ZipFile(embed) as previous:
            entries = {name: previous.read(name) for name in previous.namelist()}
        zip_fields(real, entries | {"python312.zip": nested.getvalue()})
        self.wheel(folder, "pywin32", "312", members={"pywin32.pth": b"import arbitrary_test_marker\n"})
        self.build(package, self.index(folder, real, wheels), target, status="refused", code="UNSUPPORTED_PYWIN32_LAYOUT")
        self.assertFalse(target.exists())
        self.assertFalse(list(self.parent.glob(".engraving-runtime-*")))
