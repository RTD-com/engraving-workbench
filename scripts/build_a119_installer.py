"""Prepare and seal A119 Windows Setup source inputs on an authorized build machine.

Does not fetch dependencies, execute payloads, compile the launcher, run tests, sign,
or publish anything. The sealed Inno Setup definition is compiled locally.
"""
from hashlib import sha256
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile, ZIP_STORED


def sibling(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    spec = importlib.util.spec_from_file_location("build_a119_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


payload = sibling("a119_payload")
builder = sibling("build_windows_runtime")
freeze = sibling("a509_source")
core, win, need = payload.core, payload.win, payload.need


def git(source, args):
    return subprocess.check_output(["git", "-C", str(source), *args], stderr=subprocess.DEVNULL).decode("utf-8").strip()


def _row(path, name):
    size, digest, _ = payload.hash_file(path)
    return {"path": name, "bytes": size, "sha256": digest}


def _write(path, body):
    core._atomic(path, body, lambda: core._directory(path.parent))


def icon_bytes():
    """Original small bitmap icon: dark teal sheet with white geometric linework."""
    width = height = 32
    rgba = bytearray()
    for y in reversed(range(height)):
        for x in range(width):
            inside = 3 <= x < 29 and 3 <= y < 29
            line = (8 <= x <= 23 and y in (9, 22) or 9 <= y <= 22 and x in (8, 23)
                    or (x-15)**2+(y-15)**2 in range(12, 25))
            rgba.extend((255, 250, 240, 255) if inside and line else
                        (107, 99, 35, 255) if inside else (0, 0, 0, 0))
    mask = bytes(4 * height)
    info = struct.pack("<IIIHHIIIIII", 40, width, height*2, 1, 32, 0, len(rgba), 0, 0, 0, 0)
    resource = info + rgba + mask
    return struct.pack("<HHHBBBBHHII", 0, 1, 1, width, height, 0, 0, 1, 32, len(resource), 22) + resource


def prepare(source, commit, runtime, runtime_manifest, runtime_sha, inputs, inputs_sha, output):
    src = core.Directory.capture(source)
    out = core._literal(output)
    need(payload.SHA.fullmatch(commit) is not None and git(src.path, ["rev-parse", "HEAD"]) == commit
         and not git(src.path, ["status", "--porcelain", "--untracked-files=normal"]),
         "BUILD_SOURCE", "必须明确冻结干净的公开源码提交。")
    tree = git(src.path, ["rev-parse", "HEAD^{tree}"])
    frozen = freeze.capture(src.path, commit, tree, extra=(freeze.INPUT_INDEX,))
    need(payload.SHA.fullmatch(tree) and core._separate(src.path, out), "BUILD_SOURCE", "构建输出须独立于源码。")
    parent = core.Directory.capture(out.parent)
    need(core._separate(out, core._literal(runtime))
         and core._separate(out, core._literal(runtime_manifest).parent)
         and core._separate(out, core._literal(inputs).parent),
         "BUILD_SOURCE", "制作输出须独立于运行环境和原始档案目录。")
    out.mkdir(mode=0o700)
    stage = core.Directory.capture(out)
    core.build_package(src.path, out / "candidate.zip")
    candidate_row = _row(out / "candidate.zip", "candidate.zip")
    candidate = core.verify_package(out / "candidate.zip", candidate_row["sha256"])
    frozen.compare(candidate)
    lock = candidate.payload["requirements.lock"]
    proof = win.verify_runtime(runtime, runtime_manifest, runtime_sha, lock)
    pins = builder.core._pins(lock.decode("utf-8").splitlines())
    input_path = core._literal(inputs)
    need(core._read(input_path, core.MAX_META)[0] == frozen.files[freeze.INPUT_INDEX][0],
         "INPUT_SOURCE_MISMATCH", "使用冻结版本的 S33 原档案清单。")
    _, (embed, embed_sha), _, _ = builder._inputs(input_path, inputs_sha, pins)
    bootstrap = out / "bootstrap"
    bootstrap.mkdir()
    temp = out / ".embed-stage"
    temp.mkdir()
    embedded = builder.Staged(temp, stage)
    try:
        evidence = builder._embed(embed, embed_sha, embedded)
        evidence.check()
        for row in embedded.files.values():
            file = temp / "runtime" / row["path"]
            need(payload.host_name(row["path"]), "BOOTSTRAP_LAYOUT", "未批准管理运行时成员。")
            owned = payload.Owned(core.Directory.capture(bootstrap))
            owned.copy(file, bootstrap / row["path"], row)
    finally:
        embedded.clean()
    for name in sorted(payload.HOST_FILES):
        target = bootstrap / name
        _write(target, frozen.files["scripts/" + name][0])
    _write(out / "runtime-manifest.json", core._read(core._literal(runtime_manifest), win.MAX_META)[0])
    need(_row(out / "runtime-manifest.json", "runtime-manifest.json")["sha256"] == runtime_sha,
         "RUNTIME_SHA_MISMATCH", "运行清单复制时改变。")
    runtime_files = win._runtime_manifest((out / "runtime-manifest.json").read_bytes(), lock)
    with ZipFile(out / "runtime.zip", "x", compression=ZIP_STORED, allowZip64=True) as archive:
        for name, (size, fingerprint) in runtime_files.items():
            row = core._zip_info("runtime/" + name, size)
            digest = sha256()
            written = 0
            with payload.read_witness(proof.directory.path / name, limit=max(size, 1)) as (stream, _), archive.open(row, "w") as target:
                while block := stream.read(payload.CHUNK):
                    target.write(block)
                    digest.update(block)
                    written += len(block)
            need((written, digest.hexdigest()) == (size, fingerprint), "RUNTIME_CHANGED", "运行文件复制期间改变。")
    proof.check()
    frozen.check()
    src.check()
    parent.check()
    need(git(src.path, ["rev-parse", "HEAD"]) == commit
         and not git(src.path, ["status", "--porcelain", "--untracked-files=normal"]),
         "BUILD_SOURCE", "构建输入期间源码已改变。")
    hosts = [_row(path, path.name) for path in sorted(bootstrap.iterdir(), key=lambda p: p.name)]
    need(all(payload.host_name(row["path"]) for row in hosts)
         and (payload.REQUIRED_HOST - payload.LAUNCHERS) <= {r["path"] for r in hosts},
         "BOOTSTRAP_LAYOUT", "管理环境缺失文件。")
    lines = ["// Generated from exact checked host files; do not edit.",
             "struct A119HostEntry { const wchar_t* name; unsigned long long bytes; const char* sha; };",
             "static const A119HostEntry kHostEntries[] = {"]
    for row in hosts:
        lines.append(f'    {{L"{row["path"]}", {row["bytes"]}ULL, "{row["sha256"]}"}},')
    lines.append("};")
    _write(out / "host_seal.h", ("\n".join(lines)+"\n").encode("ascii"))
    _write(out / "app.ico", icon_bytes())
    # This is a generated engine resource, not a promise of installed app version.
    _write(out / "app.rc", b'1 ICON "app.ico"\n')
    fields = {"schema": 1, "project": core.PROJECT, "version": candidate.manifest["version"],
              "commit": commit, "tree": tree, "host": hosts,
              "files": [_row(out / name, name) for name in sorted(payload.BUNDLE_FILES)]}
    # Copy only trusted source templates for local compiler. No host path strings.
    for name in ("native_launcher.cpp", "setup.iss"):
        _write(out / (name + ".src" if name.endswith(".iss") else name),
               frozen.files["installer/" + name][0])
    fields["build"] = [_row(out / name, name) for name in
                       ("host_seal.h", "app.ico", "app.rc", "native_launcher.cpp", "setup.iss.src")]
    frozen.check()
    _write(out / "prepare.json", core._json(fields))
    return {"status": "prepared", "commit": commit, "version": fields["version"],
            "prepare_sha256": core.digest(core._json(fields))}


def seal(output, prepare_sha, launcher, launcher_sha):
    out = core.Directory.capture(output)
    raw, _ = core._read(out.path / "prepare.json", core.MAX_META)
    need(core.sha(prepare_sha) and core.digest(raw) == prepare_sha, "BUILD_INPUT", "预备清单摘要不符。")
    data = core._read_json(raw)
    need(type(data) is dict and set(data) == {"schema", "project", "version", "commit", "tree", "host", "files", "build"}
         and data["schema"] == 1 and data["project"] == core.PROJECT and core.version(data["version"]),
         "BUILD_INPUT", "预备清单无效。")
    build = data.pop("build")
    names = {"host_seal.h", "app.ico", "app.rc", "native_launcher.cpp", "setup.iss.src"}
    need(type(build) is list and len(build) == len(names)
         and all(payload.file_row(row, name_ok=lambda name: name in names, max_bytes=core.MAX_FILE)
                 for row in build) and {row["path"] for row in build} == names,
         "BUILD_INPUT", "构建源资源清单无效。")
    for row in build:
        payload.validate_file(out.path / row["path"], row)
    host = core.Directory.capture(out.path / "bootstrap")
    existing = {r["path"]: r for r in data["host"]}
    need(set(p.name for p in host.path.iterdir()) == set(existing), "BUILD_INPUT", "管理资源已变化。")
    for name, row in existing.items():
        need(payload.host_name(name), "BUILD_INPUT", "未批准管理资源。")
        payload.validate_file(host.path / name, row)
    for name, row in payload._rows(data["files"]).items():
        payload.validate_file(out.path / name, row)
    compiled = core._literal(launcher)
    size, digest, _ = payload.hash_file(compiled, win.MAX_FILE)
    need(digest == launcher_sha and core.sha(launcher_sha), "BUILD_LAUNCHER", "已编译启动器摘要不符。")
    with payload.read_witness(compiled, limit=win.MAX_FILE) as (stream, _):
        need(win._windows_x64(stream.read(8192)), "BUILD_LAUNCHER", "启动器必须是 Windows x64 PE。")
    owned = payload.Owned(host)
    for name in sorted(payload.LAUNCHERS):
        row = {"path": name, "bytes": size, "sha256": digest}
        owned.copy(compiled, host.path / name, row)
    data["host"] = [_row(path, path.name) for path in sorted(host.path.iterdir(), key=lambda p: p.name)]
    manifest = core._json(data)
    expected = core.digest(manifest)
    _write(out.path / payload.MANIFEST, manifest)
    bundle = payload.verify_bundle(out.path / payload.MANIFEST, expected)
    files = []
    verifies = []
    for row in bundle.hosts.values():
        name = row["path"]
        files.append(f'Source: "bootstrap\\{name}"; DestDir: "{{tmp}}\\bootstrap"; Flags: dontcopy noencryption')
        verifies.append(f"  if CompareText(GetSHA256OfFile(ExpandConstant('{{tmp}}\\bootstrap\\{name}')), '{row['sha256']}') <> 0 then")
        verifies.append("    RaiseException('管理程序资源摘要不符。');")
    for name in ("bundle.json", *sorted(payload.BUNDLE_FILES)):
        files.append(f'Source: "{name}"; Flags: dontcopy noencryption')
    template, _ = core._read(out.path / "setup.iss.src", core.MAX_FILE)
    text = template.decode("utf-8")
    for key, replacement in (
        ("; @A119_DEFINES@", f'#define ProductVersion "{data["version"]}"\n#define BundleSHA "{expected}"'),
        ("; @A119_FILES@", "\n".join(files)), ("  // @A119_VERIFY@", "\n".join(verifies)),
    ):
        need(text.count(key) == 1, "BUILD_TEMPLATE", "安装器定义的固定生成点不符。")
        text = text.replace(key, replacement)
    _write(out.path / "setup.iss", text.encode("utf-8-sig"))
    return {"status": "sealed_source", "bundle_sha256": expected, "version": bundle.version,
            "commit": bundle.data["commit"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    for key in ("source", "commit", "runtime", "runtime-manifest", "runtime-sha", "inputs", "inputs-sha", "output"):
        p.add_argument("--" + key, required=True)
    p = sub.add_parser("seal")
    for key in ("output", "prepare-sha", "launcher", "launcher-sha"):
        p.add_argument("--" + key, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = prepare(args.source, args.commit, args.runtime, args.runtime_manifest, args.runtime_sha,
                             args.inputs, args.inputs_sha, args.output)
        else:
            result = seal(args.output, args.prepare_sha, args.launcher, args.launcher_sha)
    except (OSError, core.CandidateError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "refused", "code": getattr(exc, "code", "BUILD_IO")}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
