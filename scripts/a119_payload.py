"""A119 install-resource definitions. Reuse S33 exact package/runtime validation."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
import importlib.util
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from zipfile import ZipFile, ZIP_STORED, BadZipFile


def sibling(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Unsafe bundled management module.")
    spec = importlib.util.spec_from_file_location("a119_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


win = sibling("windows_candidate")
core = win.core
need = core.need
CHUNK = 1024**2
MAX_ARCHIVE = win.MAX_TOTAL + 64 * 1024**2
MANIFEST = "bundle.json"
HOST_FILES = {"a119_payload.py", "a119_candidate.py", "a119_lease.py",
              "windows_candidate.py", "install_candidate.py"}
LAUNCHERS = {"EngravingWorkbench.exe", "EngravingMCP.exe", "Uninstall.exe"}
REQUIRED_HOST = HOST_FILES | LAUNCHERS | {"python.exe", "python312.dll", "python3.dll",
                                      "python312.zip", "python312._pth", "LICENSE.txt"}
BUNDLE_FILES = {"candidate.zip", "runtime.zip", "runtime-manifest.json"}
SHA = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def host_name(name):
    return (type(name) is str and NAME.fullmatch(name) is not None and not core._device(name)
            and (name in HOST_FILES | LAUNCHERS or win._file_allowed(name) and "/" not in name))


def file_row(value, *, name_ok, max_bytes):
    return (type(value) is dict and set(value) == {"path", "bytes", "sha256"}
            and name_ok(value["path"]) and type(value["bytes"]) is int
            and 0 <= value["bytes"] <= max_bytes and core.sha(value["sha256"]))


@contextmanager
def read_witness(path, *, limit=MAX_ARCHIVE):
    core._directory(path.parent)
    before = path.lstat()
    need(core._regular(before) and 0 <= before.st_size <= limit,
         "RESOURCE_FILE", "资源不是有界普通文件。")
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                           | getattr(os, "O_NOFOLLOW", 0)), "rb") as stream:
        handle = os.fstat(stream.fileno())
        need(core._regular(handle) and core._stamp(handle, cross=True) == core._stamp(before, cross=True),
             "RESOURCE_CHANGED", "资源身份已改变。")
        yield stream, before
        need(core._stamp(os.fstat(stream.fileno())) == core._stamp(handle)
             and core._stamp(path.lstat()) == core._stamp(before),
             "RESOURCE_CHANGED", "资源读取期间已改变。")


def hash_file(path, limit=MAX_ARCHIVE):
    digest = sha256()
    with read_witness(path, limit=limit) as (stream, before):
        count = 0
        while block := stream.read(CHUNK):
            count += len(block)
            need(count <= before.st_size, "RESOURCE_CHANGED", "资源长度已变化。")
            digest.update(block)
        need(count == before.st_size, "RESOURCE_CHANGED", "资源长度已变化。")
    return count, digest.hexdigest(), core._identity(before)


def validate_file(path, row, *, identity=None):
    size, digest, key = hash_file(path, max(row["bytes"], 1))
    need((size, digest) == (row["bytes"], row["sha256"])
         and (identity is None or key == tuple(identity)),
         "RESOURCE_MISMATCH", "资源实际内容或身份与登记清单不符。")
    return key


def _rows(rows, *, host=False):
    limit = win.MAX_FILE if host else MAX_ARCHIVE
    allow = host_name if host else lambda n: type(n) is str and n in BUNDLE_FILES
    need(type(rows) is list and 0 < len(rows) <= (128 if host else len(BUNDLE_FILES))
         and all(file_row(row, name_ok=allow, max_bytes=limit) for row in rows),
         "INVALID_BUNDLE", "安装资源清单字段不符。")
    keys = [row["path"] for row in rows]
    need(keys == sorted(keys) and len(set(k.casefold() for k in keys)) == len(keys)
         and (REQUIRED_HOST <= set(keys) if host else set(keys) == BUNDLE_FILES),
         "INVALID_BUNDLE", "安装资源缺失、重复或排序不符。")
    return {row["path"]: row for row in rows}


@dataclass(frozen=True)
class Bundle:
    source: core.Directory
    data: dict
    hosts: dict
    files: dict
    candidate: core.Candidate
    runtime_files: dict
    manifest: bytes

    @property
    def version(self):
        return self.candidate.manifest["version"]

    @property
    def runtime_sha(self):
        return self.files["runtime-manifest.json"]["sha256"]

    @property
    def host_sha(self):
        return core.digest(core._json(self.data["host"]))

    def verify_resource(self, name):
        self.source.check()
        validate_file(self.source.path / name, self.files[name])


def verify_bundle(manifest, expected):
    path = core._literal(manifest)
    parent = core.Directory.capture(path.parent)
    raw, _ = core._read(path, core.MAX_META)
    need(core.sha(expected) and core.digest(raw) == expected, "BUNDLE_SHA_MISMATCH",
         "安装资源总清单的独立预期摘要不符。")
    data = core._read_json(raw)
    need(type(data) is dict and set(data) == {"schema", "project", "version", "commit", "tree", "host", "files"}
         and type(data["schema"]) is int and data["schema"] == 1 and data["project"] == core.PROJECT
         and core.version(data["version"]) and type(data["commit"]) is str and SHA.fullmatch(data["commit"])
         and type(data["tree"]) is str and SHA.fullmatch(data["tree"]),
         "INVALID_BUNDLE", "安装资源版本或源提交字段无效。")
    hosts = _rows(data["host"], host=True)
    files = _rows(data["files"])
    host_dir = core.Directory.capture(parent.path / "bootstrap")
    need(set(p.name for p in host_dir.path.iterdir()) == set(hosts),
         "INVALID_BUNDLE", "管理运行时出现未登记或缺失文件。")
    for name, row in hosts.items():
        validate_file(host_dir.path / name, row)
    for name, row in files.items():
        validate_file(parent.path / name, row)
    for name in {"python.exe", "python312.dll", *LAUNCHERS}:
        with read_witness(host_dir.path / name, limit=win.MAX_FILE) as (stream, _):
            need(win._windows_x64(stream.read(8192)), "HOST_ARCH", "安装管理程序或入口不是 Windows x64。")
    candidate = core.verify_package(parent.path / "candidate.zip", files["candidate.zip"]["sha256"])
    need(candidate.manifest["version"] == data["version"], "BUNDLE_VERSION", "源码候选版本与安装清单不符。")
    manifest_raw, _ = core._read(parent.path / "runtime-manifest.json", win.MAX_META)
    need(core.digest(manifest_raw) == files["runtime-manifest.json"]["sha256"], "RUNTIME_SHA_MISMATCH", "运行清单已改变。")
    runtime_files = win._runtime_manifest(manifest_raw, candidate.payload["requirements.lock"])
    parent.check()
    host_dir.check()
    return Bundle(parent, data, hosts, files, candidate, runtime_files, manifest_raw)


class Owned:
    """Track each path actually created. Never delete through unowned paths."""
    def __init__(self, root):
        self.root = root
        self.items = {}
        self.trusted = {}

    def guard(self, path):
        self.root.check()
        for parent in (path.parent, *path.parent.parents):
            if parent == self.root.path:
                return
            if parent in self.items:
                key, directory = self.items[parent]
                need(directory and core._directory(parent) == key, "INSTALL_CHANGED", "安装暂存目录已改变。")
            else:
                need(parent in self.trusted and core._directory(parent) == self.trusted[parent],
                     "INSTALL_CHANGED", "安装父目录不是本次创建或已登记目录。")
        need(False, "UNSAFE_OUTPUT", "暂存路径不在受控根内。")

    def mkdir(self, path):
        self.guard(path)
        path.mkdir(mode=0o700)
        self.items[path] = (core._directory(path), True)

    @contextmanager
    def create(self, path):
        self.guard(path)
        with path.open("xb") as stream:
            self.items[path] = (core._identity(os.fstat(stream.fileno())), False)
            yield stream
            stream.flush()
            os.fsync(stream.fileno())

    def parents(self, path):
        for base in reversed(path.parent.parents):
            if base == self.root.path or not base.is_relative_to(self.root.path):
                continue
            if base not in self.items:
                self.mkdir(base)
        if path.parent != self.root.path and path.parent not in self.items:
            self.mkdir(path.parent)

    def write(self, path, raw):
        with self.create(path) as stream:
            stream.write(raw)

    def copy(self, source, destination, row):
        digest = sha256()
        total = 0
        with read_witness(source, limit=max(row["bytes"], 1)) as (stream, before), self.create(destination) as out:
            need(before.st_size == row["bytes"], "RESOURCE_MISMATCH", "资源长度不符。")
            while block := stream.read(CHUNK):
                out.write(block)
                digest.update(block)
                total += len(block)
        need((total, digest.hexdigest()) == (row["bytes"], row["sha256"]),
             "RESOURCE_MISMATCH", "资源复制时摘要不符。")
        validate_file(destination, row, identity=self.items[destination][0])

    def cleanup(self):
        for path, (key, directory) in reversed(tuple(self.items.items())):
            try:
                self.guard(path)
                core._remove_owned(path, key, directory=directory)
            except (OSError, core.CandidateError):
                pass


def _walk_runtime(bundle, root=None, owned=None):
    """One exact member/byte verifier for extraction and read-only review."""
    need((root is None) == (owned is None), "RUNTIME_ARCHIVE", "运行资源核对模式无效。")
    archive_path = bundle.source.path / "runtime.zip"
    bundle.verify_resource("runtime.zip")
    expected = bundle.runtime_files
    try:
        with read_witness(archive_path) as (stream, _), ZipFile(stream) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            wanted = ["runtime/" + name for name in expected]
            need(not archive.comment and names == wanted and len(names) == len(set(names)),
                 "RUNTIME_ARCHIVE", "运行资源有额外、缺失、重复或乱序成员。")
            for entry, name in zip(entries, expected, strict=True):
                size, checksum = expected[name]
                mode = entry.external_attr >> 16
                need(entry.compress_type == ZIP_STORED and entry.file_size == entry.compress_size == size
                     and not entry.is_dir() and entry.flag_bits in (0, 0x800)
                     and entry.orig_filename == entry.filename and entry.create_system == 3
                     and not entry.comment and not entry.extra and stat.S_IFMT(mode) == stat.S_IFREG
                     and entry.external_attr & 0x400 == 0,
                     "RUNTIME_ARCHIVE", "运行资源成员类型、长度或压缩方式不符。")
                if owned is None:
                    sink = nullcontext(None)
                else:
                    destination = root / "runtime" / PurePosixPath(name)
                    owned.parents(destination)
                    sink = owned.create(destination)
                digest = sha256()
                count = 0
                with archive.open(entry) as src, sink as output:
                    while block := src.read(CHUNK):
                        count += len(block)
                        need(count <= size, "RUNTIME_ARCHIVE", "运行资源成员超出清单长度。")
                        digest.update(block)
                        if output is not None:
                            output.write(block)
                need((count, digest.hexdigest()) == (size, checksum),
                     "RUNTIME_ARCHIVE", "运行资源成员实际字节不符。")
        if owned is not None:
            owned.write(root / "runtime-manifest.json", bundle.manifest)
        bundle.verify_resource("runtime.zip")
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise core.CandidateError("RUNTIME_ARCHIVE", "运行资源不能可靠读取。") from exc


def extract_runtime(bundle, root, owned):
    """Extract only exact declared runtime members into the owned directory."""
    _walk_runtime(bundle, root, owned)


def verify_runtime_archive(bundle):
    """Check the archive's actual member bytes without extracting anything."""
    _walk_runtime(bundle)
