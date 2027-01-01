"""Build, verify and manage local S33 version candidates without executing payloads."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import tomllib
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo


PROJECT = "engraving-workbench"
MANIFEST = "manifest.json"
STATE = ".engraving-install.json"
LOCK = ".engraving-install.lock"
VERSIONS = "versions"
PLATFORM = {"os": "windows", "architecture": "x64", "python": "3.12"}
ICON = "src/engraving/senxincraft.ico"
FILES = {"pyproject.toml", "requirements.lock", "README.md"}
REQUIRED = FILES | {f"src/engraving/{name}.py" for name in ("__init__", "desktop", "mcp_bridge")}
MODULE = re.compile(r"src/engraving/[a-z_][a-z_0-9]*\.py")
VER = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")
HEX = re.compile(r"[a-f0-9]{64}")
PIN = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9._-]*)==([a-zA-Z0-9][a-zA-Z0-9.+!-]*)")
MAX_FILES, MAX_FILE, MAX_TOTAL, MAX_ARCHIVE = 512, 2 * 1024**2, 16 * 1024**2, 17 * 1024**2
MAX_META, MAX_VERSIONS = 128 * 1024, 32
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
WINDOWS = os.name == "nt"
DEVICE = re.compile(r"CON|PRN|AUX|NUL|CLOCK\$|COM[0-9¹²³]|LPT[0-9¹²³]", re.IGNORECASE)


class CandidateError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def need(ok, code, detail):
    if not ok:
        raise CandidateError(code, detail)


def digest(raw):
    return sha256(raw).hexdigest()


def sha(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def version(value):
    return type(value) is str and VER.fullmatch(value) is not None


def version_key(value):
    return tuple(map(int, value.split(".")))


def _json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _unique(pairs):
    row = dict(pairs)
    need(len(row) == len(pairs), "DUPLICATE_KEY", "重复的 JSON 字段。")
    return row


def _read_json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise CandidateError("INVALID_METADATA", "候选或安装状态的 JSON 无效。") from exc


def _regular(info, *, directory=False):
    check = stat.S_ISDIR if directory else stat.S_ISREG
    return (check(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & REPARSE)
            and info.st_ino != 0 and (directory or info.st_nlink == 1))


def _identity(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


def _stamp(info, *, cross=False):
    ctime = getattr(info, "st_birthtime_ns", None) if cross and WINDOWS else info.st_ctime_ns
    return _identity(info), info.st_size, info.st_mtime_ns, ctime


def _device(part):
    return DEVICE.fullmatch(part.split(".", 1)[0].rstrip(" ")) is not None


def _literal(value):
    # Don't silently resolve symlinks or '..' into unrelated locations.
    literal = os.fspath(value)
    if WINDOWS:
        literal = literal.replace("/", "\\")
        need(bool(re.match(r"^[a-zA-Z]:\\", literal)), "UNSAFE_PATH", "只允许本地盘符绝对路径。")
        parts = literal[3:].split("\\")
        valid = lambda part: (not part.endswith((" ", ".")) and not _device(part)
                              and not any(c in part for c in '<>:"|?*'))
    else:
        need(literal.startswith("/") and not literal.startswith("//"), "UNSAFE_PATH", "只允许普通绝对路径。")
        parts = literal[1:].split("/")
        valid = lambda part: "\\" not in part and ":" not in part
    need(all(part and part not in (".", "..") and part.isprintable() and valid(part) for part in parts),
         "UNSAFE_PATH", "路径不能包含空段、相对段、设备名、控制字符或别名。")
    return Path(literal)


def _directory_keys(path):
    # Check each *visible* ancestor independently; never follow a reparse point.
    result = []
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        need(_regular(info, directory=True), "UNSAFE_PATH", "目录路径必须全部是普通目录。")
        result.append(_identity(info))
    return result


def _directory(path):
    return _directory_keys(path)[-1]


@dataclass(frozen=True)
class Directory:
    path: Path
    key: tuple

    @classmethod
    def capture(cls, supplied):
        path = _literal(supplied)
        return cls(path, _directory(path))

    def check(self):
        need(_directory(self.path) == self.key, "DIRECTORY_CHANGED", "操作期间目录已更换。")


def _separate(first, second):
    return not first.is_relative_to(second) and not second.is_relative_to(first)


def _independent(first, second):
    # Check actual lineage as well as spelling (e.g. Windows short-name aliases).
    return (_separate(first.path, second.path) and first.key not in _directory_keys(second.path)
            and second.key not in _directory_keys(first.path))


def _read(path, limit, *, empty=False):
    _directory(path.parent)
    before = path.lstat()
    need(_regular(before) and (0 if empty else 1) <= before.st_size <= limit,
         "UNSAFE_FILE", "只接受大小有界的单一普通文件。")
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                                  | getattr(os, "O_NONBLOCK", 0)), "rb") as stream:
        handle = os.fstat(stream.fileno())
        need(_regular(handle) and _stamp(handle, cross=True) == _stamp(before, cross=True),
             "FILE_CHANGED", "打开的文件与已核对的路径不同。")
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        visible = path.lstat()
        need(len(raw) == before.st_size and _stamp(after) == _stamp(handle) and _stamp(visible) == _stamp(before),
             "FILE_CHANGED", "文件读取期间已更换或改变。")
    return raw, _stamp(before)


def _remove_owned(path, key, *, directory=False):
    try:
        _directory(path.parent)
        if _identity(path.lstat()) == key:
            (path.rmdir if directory else path.unlink)()
    except (OSError, CandidateError):
        # Unknown replacements and nonempty directories are never recursively removed.
        pass


def _flush(stream, raw):
    stream.write(raw)
    stream.flush()
    os.fsync(stream.fileno())


def _atomic(path, raw, check, *, replace=False):
    temporary, key = None, None
    try:
        check()
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".engraving-stage-", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            key = _identity(os.fstat(stream.fileno()))
            _flush(stream, raw)
        read, stamp = _read(temporary, len(raw))
        need(read == raw and stamp[0] == key, "FILE_CHANGED", "暂存文件与待发布内容不同。")
        check()
        need(_stamp(temporary.lstat()) == stamp, "FILE_CHANGED", "最终发布前暂存文件改变。")
        if replace:
            os.replace(temporary, path)
        elif WINDOWS:
            os.rename(temporary, path)  # Windows refuses replacing an existing leaf.
        else:
            os.link(temporary, path, follow_symlinks=False)  # POSIX atomic no-replace.
    finally:
        if temporary is not None and key is not None:
            _remove_owned(temporary, key)


def _plain_path(value):
    return type(value) is str and (value in FILES or value == ICON or
           (MODULE.fullmatch(value) is not None and not _device(value.rsplit("/", 1)[-1])))


def _pins(lines):
    results = {}
    for line in lines:
        match = PIN.fullmatch(line) if type(line) is str else None
        need(match is not None, "INVALID_LOCK", "依赖只接受唯一的 name==version，不接受 URL 或 pip 指令。")
        name = re.sub(r"[-_.]+", "-", match[1]).lower()
        need(name not in results, "INVALID_LOCK", "依赖清单包含重复项目。")
        results[name] = match[2]
    return results


def _project(payload):
    try:
        project = tomllib.loads(payload["pyproject.toml"].decode("utf-8"))["project"]
        required = _pins(project["dependencies"])
        locked = _pins(payload["requirements.lock"].decode("utf-8").splitlines())
        need(project["name"] == PROJECT and version(project["version"]) and project["requires-python"] == ">=3.12",
             "INVALID_PROJECT", "不是版本明确且采用 Python 3.12 基线的工作台候选。")
        need(project["scripts"]["engraving-workbench"] == "engraving.desktop:main"
             and project["scripts"]["engraving-mcp"] == "engraving.mcp_bridge:main",
             "INVALID_PROJECT", "工作台桌面与 MCP 入口不一致。")
        need({"pyside6", "ezdxf", "numpy", "pydantic", "mcp"} <= required.keys() <= locked.keys()
             and all(locked[name] == value for name, value in required.items()),
             "INVALID_LOCK", "工作台依赖与实际 requirements.lock 不一致。")
        return project["version"]
    except CandidateError:
        raise
    except (KeyError, TypeError, UnicodeError, ValueError, RecursionError) as exc:
        raise CandidateError("INVALID_PROJECT", "候选项目元数据或依赖不能核对。") from exc


def _manifest(raw):
    value = _read_json(raw)
    need(type(value) is dict and set(value) == {"schema", "project", "version", "platform", "files"}
         and type(value["schema"]) is int and value["schema"] == 1 and value["project"] == PROJECT
         and version(value["version"]) and value["platform"] == PLATFORM,
         "INVALID_MANIFEST", "候选清单版本、项目或 Windows x64 / Python 3.12 平台不匹配。")
    files = value["files"]
    need(type(files) is list and 0 < len(files) <= MAX_FILES, "INVALID_MANIFEST", "候选文件数异常。")
    names = []
    for row in files:
        need(type(row) is dict and set(row) == {"path", "bytes", "sha256"} and _plain_path(row["path"])
             and type(row["bytes"]) is int and 0 <= row["bytes"] <= MAX_FILE and sha(row["sha256"]),
             "INVALID_MANIFEST", "发现不在固定允许范围的文件或无效的长度/散列。")
        names.append(row["path"])
    need(names == sorted(set(names)) and REQUIRED <= set(names) and sum(row["bytes"] for row in files) <= MAX_TOTAL,
         "INVALID_MANIFEST", "候选文件未排序、有重复、超限或缺少运行时项目。")
    return value


def _verify_payload(manifest, payload, *, code="PACKAGE_MISMATCH"):
    need(set(payload) == {row["path"] for row in manifest["files"]}, code, "缺少或存在清单之外的文件。")
    for row in manifest["files"]:
        raw = payload[row["path"]]
        need(len(raw) == row["bytes"] and digest(raw) == row["sha256"], code, f"文件字节与清单不同：{row['path']}。")
    need(_project(payload) == manifest["version"], code, "项目版本与清单不一致。")


@dataclass(frozen=True)
class Candidate:
    archive_hash: str
    manifest_raw: bytes
    manifest: dict
    payload: dict

    def info(self):
        return {"project": PROJECT, "version": self.manifest["version"], "platform": dict(PLATFORM),
                "package_sha256": self.archive_hash, "manifest_sha256": digest(self.manifest_raw),
                "files": self.manifest["files"]}


def _zip_info(name, count):
    result = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    result.create_system = 3
    result.external_attr = (stat.S_IFREG | 0o600) << 16
    result.file_size = count
    return result


def _from_archive(raw, expected):
    need(sha(expected) and digest(raw) == expected, "PACKAGE_SHA_MISMATCH", "独立提供的全部候选包 SHA-256 不匹配。")
    try:
        with ZipFile(BytesIO(raw)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            need(1 < len(names) <= MAX_FILES+1 and names == sorted(set(names)) and names[0] == MANIFEST
                 and all(name.startswith("payload/") and _plain_path(name[len("payload/"):]) for name in names[1:]),
                 "INVALID_ARCHIVE", "候选成员不合预期：不接受目录、别名、重复、越界或额外内容。")
            need(not archive.comment and all(info.orig_filename == info.filename and info.create_system == 3
                 and stat.S_ISREG(info.external_attr >> 16) and info.compress_type == ZIP_STORED
                 and info.flag_bits == 0 and not (info.extra or info.comment)
                 and (1 if index == 0 else 0) <= info.file_size == info.compress_size <= (MAX_META if index == 0 else MAX_FILE)
                 for index, info in enumerate(infos)) and sum(info.file_size for info in infos[1:]) <= MAX_TOTAL,
                 "INVALID_ARCHIVE", "ZIP 成员元数据不合预期；不接受链接、加密、压缩或异常长度。")
            manifest_raw = archive.read(MANIFEST)
            manifest = _manifest(manifest_raw)
            need(names[1:] == ["payload/" + row["path"] for row in manifest["files"]],
                 "INVALID_ARCHIVE", "ZIP 成员与清单不一致。")
            payload = {row["path"]: archive.read("payload/" + row["path"]) for row in manifest["files"]}
            _verify_payload(manifest, payload)
    except (BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise CandidateError("INVALID_ARCHIVE", "候选 ZIP 无法完整读取。") from exc
    return Candidate(expected, manifest_raw, manifest, payload)


def verify_package(package, expected):
    path = _literal(package)
    raw, _ = _read(path, MAX_ARCHIVE)
    return _from_archive(raw, expected)


def build_package(source, output):
    directory = Directory.capture(source)
    output = _literal(output)
    target_parent = Directory.capture(output.parent)
    need(output.suffix == ".zip" and _separate(directory.path, output),
         "UNSAFE_OUTPUT", "请在源码目录之外明确指定另一个新的 .zip 文件。")
    source_modules = directory.path / "src" / "engraving"
    _directory(source_modules)
    modules = {p.relative_to(directory.path).as_posix() for p in source_modules.iterdir() if p.suffix == ".py" or p.name == "senxincraft.ico"}
    count = len(modules) + len(FILES)
    need(count <= MAX_FILES, "PACKAGE_LIMIT", f"候选包含 {count} 个文件，超过 {MAX_FILES} 个文件的上限。")
    need(all(_plain_path(name) for name in modules) and REQUIRED <= FILES | modules,
         "INVALID_PROJECT", "源码运行时文件缺失或名称不在白名单。")
    paths = sorted(FILES | modules)
    remaining = MAX_TOTAL
    captured = {}
    for name in paths:
        entry = _read(directory.path / name, min(remaining, MAX_FILE), empty=True)
        remaining -= len(entry[0])
        captured[name] = entry
    payload = {name: pair[0] for name, pair in captured.items()}
    manifest_raw = _json({"schema": 1, "project": PROJECT, "version": _project(payload),
                          "platform": PLATFORM, "files": [{"path": name, "bytes": len(raw), "sha256": digest(raw)}
                                                           for name, raw in payload.items()]})
    assembled = BytesIO()
    with ZipFile(assembled, "w") as archive:
        archive.writestr(_zip_info(MANIFEST, len(manifest_raw)), manifest_raw)
        for name, raw in payload.items():
            archive.writestr(_zip_info("payload/" + name, len(raw)), raw)
    raw = assembled.getvalue()
    need(len(raw) <= MAX_ARCHIVE, "PACKAGE_LIMIT", "候选 ZIP 总量超限。")
    candidate = _from_archive(raw, digest(raw))

    def guard():
        directory.check()
        target_parent.check()
        need(all(_stamp((directory.path / name).lstat()) == stamp for name, (_, stamp) in captured.items()),
             "FILE_CHANGED", "构建过程中源码文件改变。")
    _atomic(output, raw, guard)
    return candidate.info() | {"status": "built", "package": str(output)}


def _state(raw, identity):
    result = _read_json(raw)
    need(type(result) is dict and set(result) == {"schema", "project", "identity", "root_identity", "active", "versions"}
         and type(result["schema"]) is int and result["schema"] == 1 and result["project"] == PROJECT
         and type(result["identity"]) is str and re.fullmatch(r"[a-f0-9]{32}", result["identity"])
         and type(result["root_identity"]) is list and result["root_identity"] == list(identity)
         and all(type(value) is int for value in result["root_identity"])
         and type(result["versions"]) is dict and len(result["versions"]) <= MAX_VERSIONS,
         "INVALID_INSTALL_STATE", "安装根的受管状态无效。")
    versions = result["versions"]
    need(all(version(name) and type(row) is dict and set(row) == {"package_sha256", "manifest_sha256"}
             and sha(row["package_sha256"]) and sha(row["manifest_sha256"]) for name, row in versions.items())
         and (result["active"] is None or (version(result["active"]) and result["active"] in versions)),
         "INVALID_INSTALL_STATE", "活动指针或已知版本凭据无效。")
    return result


def _local_user_root(path):
    # The Windows launcher will normally create a child of LOCALAPPDATA.
    # Linux development tests may use an explicitly selected isolated temp root.
    allowed = (os.environ.get("LOCALAPPDATA"),) if WINDOWS else (str(Path.home()), "/tmp", "/var/tmp")
    for base in allowed:
        if base and Path(base).is_absolute():
            try:
                safe = Directory.capture(base).path
            except (OSError, CandidateError):
                continue
            if path != safe and path.is_relative_to(safe):
                return True
    return False


class InstallRoot:
    def __init__(self, root, workspace):
        self.root, self.workspace = Directory.capture(root), Directory.capture(workspace)
        need(_local_user_root(self.root.path) and _independent(self.root, self.workspace), "UNSAFE_INSTALL_ROOT",
             "安装根必须位于每用户存储或临时目录内，且不得是工作区、其祖先或子目录。")
        self.versions = self.root.path / VERSIONS
        self.metadata = self.root.path / STATE

    def guard(self):
        self.root.check()
        self.workspace.check()

    @contextmanager
    def locked(self):
        self.guard()
        path = self.root.path / LOCK
        try:
            path.mkdir(mode=0o700)
        except FileExistsError as exc:
            raise CandidateError("INSTALL_ROOT_BUSY", "安装根已有操作或保留的冲突项；不接管未知锁。") from exc
        key = _identity(path.lstat())
        try:
            self.guard()
            yield
        finally:
            _remove_owned(path, key, directory=True)

    def initialize(self):
        with self.locked():
            need({p.name for p in self.root.path.iterdir()} == {LOCK}, "INSTALL_ROOT_NOT_EMPTY",
                 "只初始化完全为空的独立安装根，不接管现有数据。")
            self.versions.mkdir(mode=0o700)
            key = _identity(self.versions.lstat())
            initial = {"schema": 1, "project": PROJECT, "identity": uuid4().hex, "root_identity": list(self.root.key),
                       "active": None, "versions": {}}
            try:
                _atomic(self.metadata, _json(initial), self.guard)
            except (OSError, CandidateError):
                _remove_owned(self.versions, key, directory=True)
                raise
        return {"status": "initialized", "active": None, "workspace_preserved": True}

    def load(self):
        self.guard()
        versions = Directory.capture(self.versions)
        row = _read(self.metadata, MAX_META)
        return _state(row[0], self.root.key), row, versions

    def _save(self, state, old, versions, *, before_activation=None):
        def guard():
            self.guard()
            versions.check()
            need(_read(self.metadata, MAX_META) == old, "INSTALL_STATE_CHANGED", "安装状态改变，拒绝更新活动版本。")
            if (selected := state["active"]) is not None:
                self._verify_version(versions, selected, state["versions"][selected])
                if before_activation is not None:
                    before_activation()
        _atomic(self.metadata, _json(state), guard, replace=True)

    @staticmethod
    def _verify_version(versions, name, record):
        versions.check()
        directory = Directory.capture(versions.path / name)
        raw, _ = _read(directory.path / MANIFEST, MAX_META)
        need(digest(raw) == record["manifest_sha256"], "INSTALLED_MISMATCH", "安装版本的清单已改变。")
        manifest = _manifest(raw)
        need(manifest["version"] == name, "INSTALLED_MISMATCH", "版本目录与安装清单不一致。")
        expected = {item["path"] for item in manifest["files"]}
        children = {MANIFEST, *expected}
        folders = {"src", "src/engraving"}
        for subdir in ("", *sorted(folders)):
            direct = {item for item in children | folders if Path(item).parent.as_posix() == (subdir or ".")}
            nested = Directory.capture(directory.path / subdir)
            seen = set()
            for entry in nested.path.iterdir():
                relative = entry.relative_to(directory.path).as_posix()
                need(relative in direct, "INSTALLED_MISMATCH", "安装版本中有额外文件，不允许激活。")
                seen.add(relative)
            need(seen == direct, "INSTALLED_MISMATCH", "安装版本中缺少文件，不允许激活。")
            nested.check()
        payload = {row["path"]: _read(directory.path / row["path"], row["bytes"], empty=True)[0]
                   for row in manifest["files"]}
        _verify_payload(manifest, payload, code="INSTALLED_MISMATCH")
        directory.check()
        versions.check()

    def report(self):
        state, old, versions = self.load()
        rows = []
        for name, record in sorted(state["versions"].items(), key=lambda row: version_key(row[0])):
            try:
                self._verify_version(versions, name, record)
            except (OSError, CandidateError) as exc:
                verified = False
                code = exc.code if isinstance(exc, CandidateError) else "INSTALL_IO"
            else:
                verified, code = True, None
            rows.append({"version": name, **record, "verified": verified, "error": code})
        need(_read(self.metadata, MAX_META) == old, "INSTALL_STATE_CHANGED", "检查时活动版本状态已改变。")
        unmanaged = sorted(p.name for p in versions.path.iterdir() if p.name not in state["versions"])
        versions.check()
        active = state["active"]
        return {"status": "inspected", "active": active,
                "active_verified": any(row["version"] == active and row["verified"] for row in rows),
                "versions": rows, "unmanaged_versions": unmanaged, "workspace_preserved": True}

    def install(self, package, expected, *, before_activation=None):
        path = _literal(package)
        need(not path.is_relative_to(self.root.path), "UNSAFE_PATH", "候选输入必须独立于可变安装根。")
        candidate = verify_package(path, expected)
        name = candidate.manifest["version"]
        record = {"package_sha256": candidate.archive_hash, "manifest_sha256": digest(candidate.manifest_raw)}
        with self.locked():
            state, old, versions = self.load()
            previous = state["active"]
            need(previous is None or version_key(name) >= version_key(previous), "DOWNGRADE_REQUIRES_ROLLBACK",
                 "安装不会静默降级；请明确选择已登记版本回滚。")
            known = state["versions"].get(name)
            if known is not None:
                need(known == record, "VERSION_CONFLICT", "相同版本已登记不同字节，不覆盖。")
                self._verify_version(versions, name, record)
                if previous == name:
                    if before_activation is not None:
                        before_activation()
                    return {"status": "unchanged", "active": name, "previous": previous, **record, "workspace_preserved": True}
                self._save(state | {"active": name}, old, versions, before_activation=before_activation)
            else:
                need(len(state["versions"]) < MAX_VERSIONS, "INSTALL_LIMIT", "已登记版本超限，不清理或覆盖旧版本。")
                with self._stage(versions, name, candidate):
                    self._save(state | {"active": name, "versions": state["versions"] | {name: record}}, old, versions,
                               before_activation=before_activation)
        return {"status": "activated", "active": name, "previous": previous, **record, "workspace_preserved": True}

    @contextmanager
    def _stage(self, versions, name, candidate):
        directory = versions.path / name
        owned = []
        def mkdir(path):
            self.guard()
            versions.check()
            _directory(path.parent)
            path.mkdir(mode=0o700)
            owned.append((path, _identity(path.lstat()), True))
        try:
            mkdir(directory)  # Exclusive mkdir: never replace even an empty pre-existing directory.
            mkdir(directory / "src")
            mkdir(directory / "src" / "engraving")
            for member, raw in {MANIFEST: candidate.manifest_raw, **candidate.payload}.items():
                self.guard()
                versions.check()
                path = directory / member
                _directory(path.parent)
                with path.open("xb") as stream:
                    owned.append((path, _identity(os.fstat(stream.fileno())), False))
                    _flush(stream, raw)
            yield
        except Exception:
            for path, key, is_dir in reversed(owned):
                _remove_owned(path, key, directory=is_dir)
            raise

    def rollback(self, requested, *, before_activation=None):
        need(version(requested), "INVALID_VERSION", "必须明确指定 X.Y.Z 的已登记版本。")
        with self.locked():
            state, old, versions = self.load()
            previous = state["active"]
            record = state["versions"].get(requested)
            need(record is not None, "UNKNOWN_VERSION", "所选回滚版本不在安装记录中。")
            self._verify_version(versions, requested, record)
            if requested != previous:
                self._save(state | {"active": requested}, old, versions, before_activation=before_activation)
            elif before_activation is not None:
                before_activation()
        return {"status": "unchanged" if requested == previous else "rolled_back", "active": requested,
                "previous": previous, **record, "workspace_preserved": True}

    def uninstall(self):
        with self.locked():
            state, old, versions = self.load()
            previous = state["active"]
            if previous is not None:
                self._save(state | {"active": None}, old, versions)
        return {"status": "deactivated" if previous is not None else "unchanged", "active": None, "previous": previous,
                "retained_versions": sorted(state["versions"], key=version_key), "workspace_preserved": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--source", required=True)
    build.add_argument("--output", required=True)
    for name in ("verify", "init", "status", "install", "rollback", "uninstall"):
        command = commands.add_parser(name)
        if name != "verify":
            command.add_argument("--root", required=True)
            command.add_argument("--workspace", required=True)
        if name in ("verify", "install"):
            command.add_argument("--package", required=True)
            command.add_argument("--sha256", required=True)
        if name == "rollback":
            command.add_argument("--version", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            answer = build_package(args.source, args.output)
        elif args.command == "verify":
            answer = verify_package(args.package, args.sha256).info() | {"status": "verified"}
        else:
            manager = InstallRoot(args.root, args.workspace)
            method, parameters = {"init": ("initialize", ()), "status": ("report", ()), "uninstall": ("uninstall", ()),
                                  "install": ("install", (getattr(args, "package", None), getattr(args, "sha256", None))),
                                  "rollback": ("rollback", (getattr(args, "version", None),))}[args.command]
            answer = getattr(manager, method)(*parameters)
    except (CandidateError, OSError) as exc:
        code = exc.code if isinstance(exc, CandidateError) else ("ALREADY_EXISTS" if isinstance(exc, FileExistsError) else "INSTALL_IO")
        print(json.dumps({"status": "refused", "code": code, "message": str(exc)}, ensure_ascii=True))
        return 1
    print(json.dumps(answer, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
