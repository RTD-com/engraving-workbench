"""Build an S33 portable Windows tree from an exact, independently hashed offline set."""

import argparse
from base64 import urlsafe_b64encode
from contextlib import contextmanager
import csv
import ctypes
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
import errno
from hashlib import new as new_hash
import importlib.util
from io import StringIO
from itertools import product
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib


def _sibling(name):
    path = Path(__file__).absolute().with_name(name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise OSError("Expected an ordinary script from the independently trusted checkout.")
    spec = importlib.util.spec_from_file_location("_s33_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


windows = _sibling("windows_candidate")
requirements = _sibling("runtime_requirements")
qt_shared = _sibling("runtime_qt_shared")
core = windows.core
need = core.need

MANIFEST = "runtime-manifest.json"
EMBED = re.compile(r"python-(3\.12\.(?:0|[1-9][0-9]{0,2}))-(?:embed|embeddable)-amd64\.zip")
WHEEL_PART = re.compile(r"[A-Za-z0-9_.]+")
TAG_PART = re.compile(r"[a-z0-9_]+")
RECORD_HASH = re.compile(r"(sha256|sha384|sha512)=([A-Za-z0-9_-]{43,86})")
CATALOG_EMBED = ("python-3.12.10-embed-amd64.zip", "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3")
FONTTOOLS_WHEEL = ("fonttools-4.68.0-cp312-cp312-win_amd64.whl", "fedc183bdbc3fdbfbdca26e0e04566d089cbb404712509a4e824608e9304cc77")
FONTTOOLS_MANUAL = ("fonttools-4.68.0.data/data/share/man/man1/ttx.1", 5601,
                    "13bd45f6644d5a5b6d569ce59cfef0fdfaa443280f929879b3e02d55ad09b39d")
PY312_MAGIC = (3531).to_bytes(2, "little") + b"\r\n"
WHEEL_NATIVE = {".dll", ".pyd", ".exe"}
PYWIN_VERSION = "312"
PYWIN_OMIT = {("scripts", "pywin32_postinstall.py"), ("scripts", "pywin32_testall.py"),
              ("data", "PyWin32.chm")}
PYWIN_DATA_PREFIXES = {"win32", "win32com", "win32comext", "pythonwin", "isapi", "adodbapi"}
CHUNK = 1024 * 1024
MAX_ARCHIVE = 768 * 1024**2
MAX_WHEEL_INPUTS = 96
MAX_ARCHIVE_TOTAL = 4 * 1024**3
MAX_CENTRAL = 16 * 1024**2
MAX_SMALL = 2 * 1024**2
RATIO = 500


def _literal_member(name):
    return (windows._path(name) and name == unicodedata.normalize("NFC", name)
            and all(re.search(r"~[0-9]+(?:\.|$)", part) is None for part in name.split("/")))


def _aliases(name):
    return name.casefold(), name.upper()


QT_SHARED_ALIASES = {key for path in qt_shared.MEMBERS for key in _aliases(path)}


def _direct(name, suffix):
    return type(name) is str and "/" not in name and _literal_member(name) and name.endswith(suffix)


def _present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


@dataclass(frozen=True)
class Witness:
    path: Path
    state: tuple
    handle: tuple

    def check(self):
        core._directory(self.path.parent)
        first = self.path.lstat()
        need(core._regular(first) and core._stamp(first) == self.state,
             "INPUT_CHANGED", f"源文件已更换：{self.path.name}。")
        with _plain_open(self.path) as stream:
            info = os.fstat(stream.fileno())
            need(core._regular(info) and core._stamp(info) == self.handle
                 and core._stamp(info, cross=True) == core._stamp(first, cross=True),
                 "INPUT_CHANGED", f"源文件句柄已更换：{self.path.name}。")


def _plain_open(path):
    return os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)), "rb")


def _central(stream, size):
    # This bounded format does not use multi-disk archives, comments or ZIP64.
    # Check the central directory before ZipFile allocates entry objects.
    need(size >= 22, "INVALID_ARCHIVE", "档案尾部不完整。")
    stream.seek(size-22)
    tail = stream.read(22)
    need(len(tail) == 22, "INVALID_ARCHIVE", "档案尾部在核对期间改变。")
    marker, disk, disk_cd, local_count, count, cd_size, offset, comment = struct.unpack("<4s4H2IH", tail)
    need(marker == b"PK\x05\x06" and disk == disk_cd == comment == 0
         and 0 < count == local_count <= windows.MAX_FILES and cd_size <= MAX_CENTRAL
         and 0 < offset and offset+cd_size == size-22,
         "INVALID_ARCHIVE", "档案目录超限、截断或使用不支持的 ZIP 容器形式。")
    stream.seek(0)
    need(stream.read(4) == b"PK\x03\x04", "INVALID_ARCHIVE", "不接受前置数据或自解压档案。")
    stream.seek(0)
    return count


def _pinned_essentials_cache(source, expected):
    return (source.name, expected) == qt_shared.ESSENTIALS_CACHE_WHEEL


def _file_members(archive, count, *, pinned_essentials_cache=False):
    infos = archive.infolist()
    need(len(infos) == count, "INVALID_ARCHIVE", "目录条数与实际 ZIP 不符。")
    files, explicit, aliases = {}, set(), (set(), set())
    total = 0
    for entry in infos:
        is_dir = entry.is_dir()
        name = entry.filename[:-1] if is_dir else entry.filename
        mode, attributes = stat.S_IFMT(entry.external_attr >> 16), entry.external_attr & 0xffff
        keys = _aliases(name)
        # Only the pinned wheel input may carry these exact regular-file
        # names for verification and discard; the runtime path rules stay strict.
        cache = qt_shared.ESSENTIALS_CACHE_DISCARDS.get(name) if pinned_essentials_cache and not is_dir else None
        need(entry.orig_filename == entry.filename and (_literal_member(name) or cache is not None)
             and all(key not in seen for key, seen in zip(keys, aliases, strict=True))
             and not (attributes & (0x400 | 0x8)) and mode in (0, stat.S_IFDIR if is_dir else stat.S_IFREG)
             and (is_dir or not attributes & 0x10)
             and not entry.flag_bits & ~0x80e and entry.compress_type in (ZIP_STORED, ZIP_DEFLATED),
             "INVALID_ARCHIVE_MEMBER", "档案含链接、异常路径、别名、加密或不支持项目。")
        for key, seen in zip(keys, aliases, strict=True):
            seen.add(key)
        size = entry.file_size
        need((not is_dir or size == 0) and 0 <= size <= windows.MAX_FILE
             and 0 <= entry.compress_size <= MAX_ARCHIVE
             and size <= max(1024 * 1024, RATIO * entry.compress_size),
             "ARCHIVE_LIMIT", f"档案条目长度、压缩比或类型超限：{name}。")
        if cache is not None:
            need(size == cache[0], "QT_CACHE_MEMBER_MISMATCH", f"Qt 附带缓存的原长度未登记：{name}。")
        total += size
        need(total <= windows.MAX_TOTAL, "ARCHIVE_LIMIT", "档案展开字节数超限。")
        if is_dir:
            explicit.add(name)
        else:
            files[name] = entry
    dirs = windows._folders(files)
    all_entries = dirs | files.keys()
    need(not (dirs & files.keys()) and explicit <= dirs
         and all(len({key(value) for value in all_entries}) == len(all_entries) for key in (str.casefold, str.upper)),
         "INVALID_ARCHIVE_MEMBER", "目录冲突、Windows 别名或无有效载荷的目录。")
    need(not pinned_essentials_cache or qt_shared.ESSENTIALS_CACHE_DISCARDS.keys() <= files.keys(),
         "QT_CACHE_MEMBER_MISMATCH", "固定 Qt Essentials 原档案未完整提供两项登记缓存。")
    return files, total


@contextmanager
def _archive(source, expected):
    core._directory(source.parent)
    first = source.lstat()
    need(core._regular(first) and 0 < first.st_size <= MAX_ARCHIVE, "INVALID_ARCHIVE", "档案须是大小有界的普通文件。")
    with _plain_open(source) as stream:
        info = os.fstat(stream.fileno())
        state, handle = core._stamp(first), core._stamp(info)
        need(core._regular(info) and core._stamp(info, cross=True) == core._stamp(first, cross=True),
             "INPUT_CHANGED", "源档案句柄与普通路径不符。")
        remaining, digest = first.st_size, new_hash("sha256")
        while remaining:
            chunk = stream.read(min(remaining, CHUNK))
            need(chunk, "INPUT_CHANGED", "外部摘要核对还未读取完整档案。")
            digest.update(chunk)
            remaining -= len(chunk)
        need(not stream.read(1) and core._stamp(os.fstat(stream.fileno())) == handle and digest.hexdigest() == expected,
             "INPUT_SHA_MISMATCH", f"档案与独立预期 SHA-256 不一致：{source.name}。")
        witness = Witness(source, state, handle)
        count = _central(stream, first.st_size)
        try:
            with ZipFile(stream) as zipped:
                files, expanded = _file_members(zipped, count,
                                               pinned_essentials_cache=_pinned_essentials_cache(source, expected))
                yield zipped, files, expanded, witness
        except (BadZipFile, RuntimeError, struct.error, NotImplementedError, EOFError, zlib.error) as error:
            raise core.CandidateError("INVALID_ARCHIVE", f"不完整或不可验证的 ZIP：{source.name}。") from error
        need(core._stamp(os.fstat(stream.fileno())) == handle, "INPUT_CHANGED", "档案在解包时被修改。")
        witness.check()


def _small(archive, entry, maximum=MAX_SMALL):
    need(entry.file_size <= maximum, "ARCHIVE_LIMIT", f"元数据超限：{entry.filename}。")
    with archive.open(entry) as stream:
        raw = stream.read(maximum+1)
    need(len(raw) == entry.file_size, "INVALID_ARCHIVE", "档案元数据长度不符。")
    return raw


def _tag_set(raw):
    parts = [section.split(".") for section in raw.split("-")]
    need(len(parts) == 3 and all(0 < len(item) <= 12 and len(set(item)) == len(item)
                                and all(TAG_PART.fullmatch(token) for token in item) for item in parts),
         "INVALID_WHEEL_TAG", "Wheel 文件名压缩标签格式无效。")
    tags = {"-".join(item) for item in product(*parts)}
    need(len(tags) <= 64, "INVALID_WHEEL_TAG", "Wheel 标签展开过多。")
    return tags


def _compatible(tag):
    interpreter, abi, platform = tag.split("-")
    possible = re.fullmatch(r"(?:cp|py)3(\d{1,2})?", interpreter)
    if platform not in ("any", "win_amd64") or not possible:
        return False
    number = int(possible[1]) if possible[1] is not None else None
    if interpreter.startswith("py"):
        return abi == "none" and (number is None or number <= 12)
    return (interpreter == "cp312" and (abi == "none" or abi == "cp312" and platform == "win_amd64")
            or abi == "abi3" and number is not None and 2 <= number <= 12 and platform == "win_amd64")


@dataclass(frozen=True)
class WheelName:
    key: str
    version: str
    info: str
    data: str
    build: str | None
    tags: set


def _wheel_name(name, pins):
    splits = name[:-4].split("-")
    need(len(splits) in (5, 6) and all(WHEEL_PART.fullmatch(part) for part in splits),
         "INVALID_WHEEL_NAME", f"Wheel 名称无法解析：{name}。")
    distribution, version = splits[:2]
    key = requirements.normalized(distribution)
    need(key in pins and version == pins[key], "WHEEL_LOCK_MISMATCH", f"Wheel 不属于准确的锁定版本：{name}。")
    tag = _tag_set("-".join(splits[-3:]))
    need(any(_compatible(item) for item in tag) and all(item.endswith(("-any", "-win_amd64")) for item in tag),
         "INVALID_WHEEL_TAG", f"未证明适合 Windows CPython 3.12 x64：{name}。")
    build = splits[2] if len(splits) == 6 else None
    need(build is None or re.fullmatch(r"[0-9][a-zA-Z0-9_]*", build), "INVALID_WHEEL_NAME", "Wheel 构建标签无效。")
    return WheelName(key, version, f"{distribution}-{version}.dist-info", f"{distribution}-{version}.data", build, tag)


def _headers(raw):
    parsed = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
    need(not parsed.defects, "INVALID_WHEEL_METADATA", "Wheel 元数据头格式损坏。")
    return parsed


def _single(headers, key, *, required=True):
    values = headers.get_all(key, [])
    need(len(values) == 1 or (not required and not values), "INVALID_WHEEL_METADATA", f"元数据字段不唯一：{key}。")
    return str(values[0]).strip() if values else None


def _records(archive, files, info):
    record_name = info.info + "/RECORD"
    try:
        source = _small(archive, files[record_name], windows.MAX_META).decode("utf-8")
        rows = csv.reader(StringIO(source, newline=""), strict=True)
        result = {}
        for row in rows:
            need(len(row) == 3 and row[0] in files and row[0] not in result,
                 "INVALID_WHEEL_RECORD", "RECORD 未严格对应档案普通文件或包含重复/路径别名。")
            name, encoded, size = row
            if name == record_name:
                need(not encoded and not size, "INVALID_WHEEL_RECORD", "RECORD 自身不能声明自散列或长度。")
                result[name] = None
            else:
                parsed = RECORD_HASH.fullmatch(encoded)
                need(parsed and size == str(files[name].file_size), "INVALID_WHEEL_RECORD", f"不安全或不匹配的 RECORD：{name}。")
                result[name] = parsed.groups()
        need(result.keys() == files.keys(), "INVALID_WHEEL_RECORD", "RECORD 没有覆盖每个可解包的文件。")
        return result
    except (UnicodeError, csv.Error) as exc:
        raise core.CandidateError("INVALID_WHEEL_RECORD", "RECORD CSV 无法安全解释。") from exc


def _validate_wheel(archive, files, info, python):
    base = info.info
    need({f"{base}/{item}" for item in ("METADATA", "WHEEL", "RECORD")} <= files.keys()
         and {path.split("/", 1)[0] for path in files if path.split("/", 1)[0].lower().endswith(".dist-info")} == {base},
         "INVALID_WHEEL_METADATA", "Wheel 必须与唯一的实际发行包元数据目录一致。")
    wheel, metadata = (_headers(_small(archive, files[f"{base}/{name}"])) for name in ("WHEEL", "METADATA"))
    tags = [str(item).strip() for item in wheel.get_all("Tag", [])]
    need(_single(wheel, "Wheel-Version") == "1.0" and _single(wheel, "Root-Is-Purelib") in ("true", "false")
         and len(tags) == len(info.tags) and set(tags) == info.tags and _single(wheel, "Build", required=False) == info.build
         and requirements.normalized(_single(metadata, "Name")) == info.key and _single(metadata, "Version") == info.version,
         "INVALID_WHEEL_METADATA", "Wheel 身份、标签、布局或版本与文件名/锁不一致。")
    try:
        bound = _single(metadata, "Requires-Python", required=False)
        need(bound is None or requirements.matches(python, bound), "WHEEL_REQUIRES_PYTHON", "该发行包不接受此 Python 补丁版本。")
        extras = [str(item).strip() for item in metadata.get_all("Provides-Extra", [])]
        extra_keys = {requirements.normalized(extra) for extra in extras}
        need(all(re.fullmatch(requirements.NAME, extra) for extra in extras) and len(extras) == len(extra_keys) <= 64,
             "INVALID_WHEEL_METADATA", "发行包的可选依赖声明异常。")
        declared = metadata.get_all("Requires-Dist", [])
        need(len(declared) <= 384, "INVALID_WHEEL_METADATA", "发行包依赖声明超限。")
        dependencies = tuple(requirements.requirement(str(item)) for item in declared)
    except ValueError as exc:
        if isinstance(exc, core.CandidateError):
            raise
        raise core.CandidateError("WHEEL_DEPENDENCIES_UNPROVEN", f"独立核对依赖时发现不明条件：{exc}。") from exc
    return _records(archive, files, info), (extra_keys, dependencies)


def _wheel_destination(name, info):
    if name.startswith(info.data + "/"):
        scheme, sep, target = name[len(info.data)+1:].partition("/")
        need(bool(sep), "UNSUPPORTED_WHEEL_LAYOUT", "Wheel 数据类别缺少具体文件。")
        if scheme not in ("purelib", "platlib"):
            pywin = info.key == "pywin32" and info.version == PYWIN_VERSION
            if pywin and (scheme, target) in PYWIN_OMIT:
                return None
            need(pywin and scheme == "data" and target.split("/", 1)[0] in PYWIN_DATA_PREFIXES and "/" in target,
                 "UNSUPPORTED_WHEEL_LAYOUT", f"不会部署到其他安装位置：{name}。")
        need(not target.split("/", 1)[0].lower().endswith((".dist-info", ".data")),
             "UNSUPPORTED_WHEEL_LAYOUT", "Wheel 数据不能替换发行包一级元数据目录。")
    else:
        need(not name.split("/", 1)[0].lower().endswith(".data"), "UNSUPPORTED_WHEEL_LAYOUT", "Wheel 出现不属于本发行包的数据。")
        target = name
    leaf = target.rsplit("/", 1)[-1].casefold()
    if leaf.endswith(".pth"):
        need(info.key == "pywin32" and info.version == PYWIN_VERSION and target == "pywin32.pth",
             "UNSUPPORTED_WHEEL_LAYOUT", "不采纳未知 .pth 或启动注入。")
    need(leaf not in ("sitecustomize.py", "usercustomize.py") and windows._file_allowed(f"{windows.SITE}/{target}")
         and target != info.info + "/RECORD.jws" and target != info.info + "/RECORD.p7s",
         "UNSUPPORTED_WHEEL_LAYOUT", f"无法安全映射 Wheel 成员：{name}。")
    return target


def _qt_shared_member(source, expected, info, entry, target, native):
    # _archive has already verified the whole ZIP by this exact name and SHA;
    # its distribution/ABI and the complete original RECORD were also checked.
    if target is None or qt_shared.WHEELS.get(info.key) != (source.name, expected):
        return None
    seal = qt_shared.MEMBERS.get(target)
    if seal is None:
        need(not any(alias in QT_SHARED_ALIASES for alias in _aliases(target)),
             "OUTPUT_COLLISION", f"Qt 共享路径必须与已登记字面路径完全一致：{target}。")
        return None
    owners, size, _ = seal
    need(info.key in owners and entry.filename == target and not native,
         "OUTPUT_COLLISION", f"Qt 共享路径的原 wheel、原路径或类型未登记：{target}。")
    need(entry.file_size == size, "QT_SHARED_MEMBER_MISMATCH", f"Qt 共享成员的原长度未登记：{target}。")
    return seal


def _out_hash(checksum):
    return urlsafe_b64encode(checksum.digest()).decode("ascii").rstrip("=")


class Staged:
    """All owned vertices are known; never traverse or delete unknown additions."""
    def __init__(self, root, parent):
        self.root, self.parent = root, parent
        self.owned = {root: (core._directory(root), True)}
        self.spelling = {}
        self.files = {}
        self.qt_owners = {}
        self.total = 0

    def _claim(self, relative, *, directory):
        path = self.root / relative
        self.parent.check()
        for pos in (path.parent, *path.parent.parents):
            if pos in self.owned:
                need(core._directory(pos) == self.owned[pos][0], "OUTPUT_CHANGED", "暂存路径已被替换。")
            if pos == self.root:
                break
        for key in _aliases(relative):
            known = self.spelling.get(key)
            need(known is None or directory and known == (relative, True),
                 "OUTPUT_COLLISION", f"展开到运行环境的文件或目录名冲突：{relative}。")
        for key in _aliases(relative):
            self.spelling[key] = relative, directory
        return path

    def _parents(self, relative):
        for folder in reversed(Path(relative).parents):
            if folder == Path("."):
                continue
            name = folder.as_posix()
            path = self._claim(name, directory=True)
            if path not in self.owned:
                path.mkdir(mode=0o700)
                self.owned[path] = core._directory(path), True

    @contextmanager
    def open(self, relative):
        self._parents(relative)
        path = self._claim(relative, directory=False)
        with path.open("xb") as stream:
            self.owned[path] = core._identity(os.fstat(stream.fileno())), False
            yield stream
            stream.flush()
            os.fsync(stream.fileno())

    def record(self, relative, size, checksum):
        if relative.startswith("runtime/"):
            runtime_path = relative[len("runtime/"):]
            self.total += size
            self.files[runtime_path] = {"path": runtime_path, "bytes": size, "sha256": checksum.hexdigest()}
            need(len(self.files) <= windows.MAX_FILES and self.total <= windows.MAX_TOTAL,
                 "OUTPUT_LIMIT", "运行环境文件数或总量超限。")
        return checksum

    def generated(self, relative, raw):
        with self.open(relative) as stream:
            stream.write(raw)
        self.record(relative, len(raw), new_hash("sha256", raw))

    def shared_bytes(self, relative, size, digest):
        # Only re-read our exact ordinary file, not an unowned predecessor
        # with equal bytes or a path that aliases a first owner.
        row = self.files.get(relative.removeprefix("runtime/"))
        need(row is not None and (row["bytes"], row["sha256"]) == (size, digest)
             and all(self.spelling.get(key) == (relative, False) for key in _aliases(relative)),
             "OUTPUT_CHANGED", f"暂存的 Qt 共享文件或字面路径不符：{relative}。")
        path = self.root / relative

        def check_parents():
            self.parent.check()
            for pos in path.parents:
                need(self.owned.get(pos) == (core._directory(pos), True),
                     "OUTPUT_CHANGED", f"Qt 共享文件的受管父目录已变化：{relative}。")
                if pos == self.root:
                    break

        check_parents()
        before = path.lstat()
        need(core._regular(before) and self.owned.get(path) == (core._identity(before), False),
             "OUTPUT_CHANGED", f"Qt 共享文件不再是本次写入的普通文件：{relative}。")
        raw, stamp = core._read(path, size)
        check_parents()
        need(core._stamp(before) == stamp == core._stamp(path.lstat())
             and len(raw) == size and core.digest(raw) == digest,
             "OUTPUT_CHANGED", f"Qt 共享文件的实际字节或身份已变化：{relative}。")
        return raw

    def confirm_qt_shares(self, proof):
        for target, observed in self.qt_owners.items():
            need(observed == set(qt_shared.MEMBERS[target][0]),
                 "QT_SHARED_OWNERS_INCOMPLETE", f"Qt 共享文件缺少原登记 wheel 的独立读回：{target}。")
            name = f"{windows.SITE}/{target}"
            stamp = proof.stamps.get(name)
            need(stamp is not None and self.owned.get(self.root / "runtime" / name) == (stamp[0], False),
                 "OUTPUT_CHANGED", f"在产物读回时 Qt 共享文件的身份已变化：{target}。")

    def clean(self):
        for path, (identity, is_dir) in reversed(self.owned.items()):
            core._remove_owned(path, identity, directory=is_dir)


def _file_bytes(archive, entry, stage, destination, *, record=None, native=False, same_as=None):
    raw_hash = new_hash("sha256")
    entry_hash = new_hash(record[0]) if record else None
    head = bytearray()
    remaining = entry.file_size
    identical = same_as is None or len(same_as) == entry.file_size

    @contextmanager
    def output():
        if destination is None:
            yield None
        else:
            with stage.open(destination) as out:
                yield out

    with archive.open(entry) as stream, output() as out:
        while remaining:
            raw = stream.read(min(remaining, CHUNK))
            need(raw, "INVALID_ARCHIVE", "ZIP 条目提前结束。")
            remaining -= len(raw)
            if same_as is not None:
                end = entry.file_size - remaining
                identical = identical and raw == same_as[end - len(raw):end]
            raw_hash.update(raw)
            if entry_hash is not None:
                entry_hash.update(raw)
            if native and len(head) < 64 * 1024:
                head.extend(raw[:64*1024-len(head)])
            if out is not None:
                out.write(raw)
        need(not stream.read(1), "ARCHIVE_LIMIT", "ZIP 展开超出声明长度。")
        need(not record or _out_hash(entry_hash) == record[1], "WHEEL_RECORD_MISMATCH",
             f"按 RECORD 独立读回散列失败：{entry.filename}。")
        need(identical, "QT_SHARED_MEMBER_MISMATCH", f"各 Qt wheel 的实际共享字节不同：{entry.filename}。")
        need(not native or windows._windows_x64(head), "INVALID_RUNTIME_ABI", f"不是 Windows x64 原生组件：{entry.filename}。")
    if destination is not None:
        stage.record(destination, entry.file_size, raw_hash)
    return raw_hash


def _stdlib(path):
    # Confirm the official 3.12 bytecode family without importing or deserializing code.
    with path.open("rb") as stream:
        count = _central(stream, path.stat().st_size)
        try:
            with ZipFile(stream) as archive:
                items, size = _file_members(archive, count)
                named = {"encodings/__init__.pyc", "runpy.pyc", "importlib/__init__.pyc"}
                need(named <= items.keys() and size <= 256*1024**2, "INVALID_EMBED_STDLIB", "标准库索引缺项或超量。")
                for key, info in items.items():
                    with archive.open(info) as compiled:
                        remaining = info.file_size
                        if key in named:
                            header = compiled.read(16)
                            need(len(header) == 16 and header[:4] == PY312_MAGIC, "INVALID_EMBED_STDLIB",
                                 "标准库字节码不是稳定 CPython 3.12。")
                            remaining -= len(header)
                        while remaining:
                            block = compiled.read(min(remaining, CHUNK))
                            need(bool(block), "INVALID_EMBED_STDLIB", "标准库成员截断。")
                            remaining -= len(block)
                        need(not compiled.read(1), "INVALID_EMBED_STDLIB", "标准库成员长度不同。")
        except (BadZipFile, zlib.error) as error:
            raise core.CandidateError("INVALID_EMBED_STDLIB", "嵌套标准库档案损坏。") from error


def _embed(source, expected, stage):
    with _archive(source, expected) as (archive, files, _, witness):
        need({windows.PYTHON, "python312.dll", "python3.dll", windows.STDLIB, windows.PTH, "LICENSE.txt"} <= files.keys()
             and len(files) <= 96 and all("/" not in path and windows._file_allowed(path) for path in files),
             "INVALID_EMBED_LAYOUT", "不是受支持的普通 CPython Windows x64 embeddable 布局。")
        if windows.CATALOG in files:
            need((source.name, expected) == CATALOG_EMBED and files[windows.CATALOG].file_size == windows.CATALOG_SEAL[0],
                 "UNKNOWN_PYTHON_CATALOG", "附带 python.cat 的原档案名称、整体摘要或成员长度未登记。")
        for name, entry in sorted(files.items()):
            computed = _file_bytes(archive, entry, stage, f"runtime/{name}", native=Path(name).suffix.lower() in WHEEL_NATIVE)
            if name == windows.CATALOG:
                need(computed.hexdigest() == windows.CATALOG_SEAL[1], "UNKNOWN_PYTHON_CATALOG", "python.cat 实际字节未登记。")
        _stdlib(stage.root / "runtime" / windows.STDLIB)
    return witness


def _wheel(source, expected, info, python, stage):
    with _archive(source, expected) as (archive, files, size, witness):
        recorded, depends = _validate_wheel(archive, files, info, python)
        local, omitted = [], []
        record_name = info.info + "/RECORD"
        cache_discards = qt_shared.ESSENTIALS_CACHE_DISCARDS if _pinned_essentials_cache(source, expected) else {}
        pywin_targets = set()
        for name, entry in sorted(files.items()):
            if name == record_name:
                continue
            # The sealed upstream wheel ships one non-runtime Unix manual.
            # Read it through the same ZIP/RECORD path without placing it
            # anywhere. Unregistered .data members still fail to map.
            manual = (source.name, expected) == FONTTOOLS_WHEEL and name == FONTTOOLS_MANUAL[0]
            if manual:
                need(entry.file_size == FONTTOOLS_MANUAL[1], "UNKNOWN_FONTTOOLS_MANUAL", "ttx.1 的原成员长度未登记。")
            # Keep these opaque bytes in the original RECORD checks, but do
            # not let this ingestion-only exception create any installed path.
            cache = cache_discards.get(name)
            target = None if manual or cache is not None else _wheel_destination(name, info)
            destination = None if target is None else f"runtime/{windows.SITE}/{target}"
            native = Path(name).suffix.lower() in WHEEL_NATIVE
            need(not native or any(tag.endswith("-win_amd64") and _compatible(tag) for tag in info.tags),
                 "INVALID_WHEEL_TAG", "通用纯 Python wheel 不可携带 Windows 原生模块。")
            seal = _qt_shared_member(source, expected, info, entry, target, native)
            prior = None
            if seal is not None:
                owners, size, digest = seal
                observed = stage.qt_owners.get(target)
                if observed is not None:
                    need(info.key not in observed and observed < set(owners),
                         "OUTPUT_COLLISION", f"Qt 共享路径有重复或额外的来源：{target}。")
                    prior = stage.shared_bytes(destination, size, digest)
            # Always independently stream this member and its own RECORD, even
            # when the exact registered target already belongs to this stage.
            checksum = _file_bytes(archive, entry, stage, None if prior is not None else destination,
                                   record=recorded[name], native=native, same_as=prior)
            if seal is not None:
                need(checksum.hexdigest() == digest, "QT_SHARED_MEMBER_MISMATCH", f"Qt 共享成员的实际字节未登记：{target}。")
                stage.qt_owners.setdefault(target, set()).add(info.key)
            if manual:
                need(checksum.hexdigest() == FONTTOOLS_MANUAL[2], "UNKNOWN_FONTTOOLS_MANUAL", "ttx.1 的实际字节未登记。")
            if cache is not None:
                need(checksum.hexdigest() == cache[1], "QT_CACHE_MEMBER_MISMATCH", f"Qt 附带缓存的实际字节未登记：{name}。")
            if target is None:
                omitted.append(name)
            else:
                pywin_targets.add(target)
                local.append((target, "sha256="+_out_hash(checksum), str(entry.file_size)))
        if info.key == "pywin32":
            need(info.version == PYWIN_VERSION and windows._pywin32_paths(pywin_targets),
                 "UNSUPPORTED_PYWIN32_LAYOUT", "完整 pywin32 b312 便携路径无法按已知范围独立核对。")
        record = StringIO(newline="")
        writer = csv.writer(record, lineterminator="\n")
        writer.writerows(sorted(local + [(record_name, "", "")]))
        stage.generated(f"runtime/{windows.SITE}/{record_name}", record.getvalue().encode("utf-8"))
    return depends, size, witness, omitted


def _inputs(manifest_path, expected, pins):
    raw, stamp = core._read(manifest_path, core.MAX_META)
    need(core.sha(expected) and core.digest(raw) == expected, "INPUT_MANIFEST_SHA_MISMATCH",
         "离线来源清单的独立预期 SHA-256 不匹配。")
    manifest = core._read_json(raw)
    need(type(manifest) is dict and set(manifest) == {"schema", "python", "wheels"}
         and type(manifest["schema"]) is int and manifest["schema"] == 1 and type(manifest["wheels"]) is list
         and 0 <= len(manifest["wheels"]) <= MAX_WHEEL_INPUTS,
         "INVALID_INPUT_MANIFEST", "离线来源清单字段、类型或数量无效。")

    def row(item, suffix):
        need(type(item) is dict and set(item) == {"path", "sha256"} and _direct(item["path"], suffix)
             and core.sha(item["sha256"]), "INVALID_INPUT_MANIFEST", "只接受清单同级的单一档案名和预期 SHA-256。")
        return manifest_path.parent / item["path"], item["sha256"]

    runtime = row(manifest["python"], ".zip")
    python = EMBED.fullmatch(runtime[0].name)
    need(python, "INVALID_EMBED_NAME", "指定原版 CPython 3.12.x Windows x64 embeddable ZIP 文件名。")
    wheels = {}
    for value in manifest["wheels"]:
        path, fingerprint = row(value, ".whl")
        info = _wheel_name(path.name, pins)
        need(info.key not in wheels, "WHEEL_LOCK_MISMATCH", f"同一锁定发行包出现多个候选：{info.key}。")
        wheels[info.key] = path, fingerprint, info
    need(wheels.keys() == pins.keys(), "WHEEL_LOCK_MISMATCH", "离线 wheel 集合与全部锁定依赖不完全相等。")
    return python[1], runtime, wheels, stamp


def _new_directory(source, target):
    if core.WINDOWS:
        os.rename(source, target)  # Windows rename refuses every existing destination.
        return
    if sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        need(rename is not None, "NO_ATOMIC_PUBLICATION", "没有可用的不覆盖目录发布原语。")
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) == 0:  # AT_FDCWD, RENAME_NOREPLACE
            return
        result = ctypes.get_errno()
        need(result not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP),
             "NO_ATOMIC_PUBLICATION", "当前文件系统不支持可靠的不覆盖目录发布。")
        raise OSError(result, os.strerror(result))
    raise core.CandidateError("NO_ATOMIC_PUBLICATION", "此构建只在配置了不覆盖机制的 Windows 或 Linux 上运行。")


def build_runtime(package, package_sha256, inputs, inputs_sha256, output):
    package = core._literal(package)
    path = core._literal(inputs)
    target = core._literal(output)
    parent = core.Directory.capture(target.parent)
    need(core._local_user_root(target) and not _present(target) and not core._device(target.name)
         and _literal_member(target.name), "UNSAFE_OR_EXISTING_OUTPUT", "输出需是每用户目录下新的普通目录名。")
    package_raw, package_stamp = core._read(package, core.MAX_ARCHIVE)
    candidate = core._from_archive(package_raw, package_sha256)
    lock = candidate.payload["requirements.lock"]
    pins = core._pins(lock.decode("utf-8").splitlines())
    python, embed, wheels, stamp = _inputs(path, inputs_sha256, pins)
    all_inputs = (package, path, embed[0], *(item[0] for item in wheels.values()))
    need(all(core._separate(target, item) for item in all_inputs), "UNSAFE_OR_EXISTING_OUTPUT", "不能把源资料作为输出目录。")
    need(sum(item.lstat().st_size for item in all_inputs) <= MAX_ARCHIVE_TOTAL,
         "ARCHIVE_LIMIT", "所有输入档案总量超限。")
    stage = Staged(Path(tempfile.mkdtemp(prefix=".engraving-runtime-", dir=parent.path)), parent)
    published = False
    try:
        witnesses = [_embed(*embed, stage)]
        metadata, skipped, expanded = {}, {}, stage.total
        for key, (source, fingerprint, info) in sorted(wheels.items()):
            report, size, witness, omitted = _wheel(source, fingerprint, info, python, stage)
            metadata[key] = report
            expanded += size
            need(expanded <= windows.MAX_TOTAL, "ARCHIVE_LIMIT", "全部展开材料超限。")
            witnesses.append(witness)
            if omitted:
                skipped[key] = omitted
        try:
            requirements.check_dependencies(pins, metadata, python)
        except ValueError as exc:
            raise core.CandidateError("WHEEL_DEPENDENCIES_UNPROVEN", f"依赖条件无法证明：{exc}。") from exc
        raw = core._json({"schema": 1, "platform": core.PLATFORM, "lock_sha256": core.digest(lock),
                         "files": [row for _, row in sorted(stage.files.items())]})
        stage.generated(MANIFEST, raw)
        fingerprint = core.digest(raw)
        proof = windows.verify_runtime(stage.root / "runtime", stage.root / MANIFEST, fingerprint, lock)
        stage.confirm_qt_shares(proof)
        for witness in witnesses:
            witness.check()
        final_inputs, input_stamp = core._read(path, core.MAX_META)
        final_package, final_package_stamp = core._read(package, core.MAX_ARCHIVE)
        need(input_stamp == stamp and core.digest(final_inputs) == inputs_sha256
             and final_package_stamp == package_stamp and core.digest(final_package) == package_sha256,
             "INPUT_CHANGED", "来源清单或候选包已被替换。")
        parent.check()
        proof.check()
        need(core._directory(stage.root) == stage.owned[stage.root][0]
             and {child.name for child in stage.root.iterdir()} == {"runtime", MANIFEST},
             "OUTPUT_CHANGED", "暂存目录已被替换或含未知内容。")
        _new_directory(stage.root, target)
        published = True
        try:
            parent.check()
            need(core._directory(target) == stage.owned[stage.root][0]
                 and {child.name for child in target.iterdir()} == {"runtime", MANIFEST},
                 "OUTPUT_CHANGED", "放置后不再是刚刚发布的受管目录。")
            proof = windows.verify_runtime(target / "runtime", target / MANIFEST, fingerprint, lock)
            stage.confirm_qt_shares(proof)
            need(core._directory(target) == stage.owned[stage.root][0]
                 and {child.name for child in target.iterdir()} == {"runtime", MANIFEST},
                 "OUTPUT_CHANGED", "最终读回时受管目录已变化。")
        except (OSError, core.CandidateError) as exc:
            # The no-replace move really happened. Do not delete a published
            # location, or report a trusted verification digest if it changed.
            return {"status": "runtime_placed_unverified", "output": str(target), "runtime_sha256": None,
                    "code": exc.code if isinstance(exc, core.CandidateError) else "RUNTIME_BUILD_IO",
                    "message": str(exc)}
    finally:
        if not published:
            stage.clean()
    return proof.info() | {"status": "runtime_built", "output": str(target), "runtime": str(target / "runtime"),
                           "runtime_manifest": str(target / MANIFEST), "input_manifest_sha256": inputs_sha256,
                           "package_sha256": package_sha256, "python_version": python, "wheel_count": len(wheels),
                           "omitted_pywin32_files": skipped.get("pywin32", []),
                           "omitted_fonttools_files": skipped.get("fonttools", []),
                           "omitted_pyside6_essentials_caches": skipped.get("pyside6-essentials", [])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="command", required=True).add_parser("build")
    for name in ("package", "sha256", "inputs", "inputs-sha256", "output"):
        cmd.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    try:
        result = build_runtime(args.package, args.sha256, args.inputs, args.inputs_sha256, args.output)
    except (core.CandidateError, OSError) as exc:
        code = exc.code if isinstance(exc, core.CandidateError) else ("OUTPUT_EXISTS" if isinstance(exc, FileExistsError) else "RUNTIME_BUILD_IO")
        print(json.dumps({"status": "refused", "code": code, "message": str(exc)}, ensure_ascii=True))
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "runtime_built" else 1


if __name__ == "__main__":
    raise SystemExit(main())
