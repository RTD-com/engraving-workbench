"""Local crash checkpoints of committed drawings, independent of project save state."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from uuid import uuid4

from . import storage
from .document import Drawing, WorkbenchError
from .handoff_context import workspace_key

MAX_MANIFEST = 16 * 1024
MAX_PAYLOAD = 128 * 1024 * 1024
MAX_RECORDS = 16
MAX_FILES = 64
MAX_STORE_BYTES = 512 * 1024 * 1024
_VERSION = 1
_ID = r"[0-9a-f]{32}"
_SHA = r"[0-9a-f]{64}"
_MANIFEST = re.compile(rf"({_ID})\.recovery\.json")
_PAYLOAD = re.compile(rf"({_ID})-({_ID})\.cad\.json")


def _error(code, text):
    return WorkbenchError(code, text)


def _match(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _plain_name(path):
    return ("" if path is None else "".join(c if c.isprintable() and c not in "/\\" else "?"
                                             for c in path.name)[:255])


def _path_key(path):
    return sha256(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()


def _not_link(info):
    return (not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _safe_file(path):
    info = path.lstat()
    if not _not_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise _error("RECOVERY_UNSAFE_PATH", "恢复记录不是独立普通文件，未读取或覆盖。")
    return info


def _safe_dir(path):
    info = path.lstat()
    if not _not_link(info) or not stat.S_ISDIR(info.st_mode):
        raise _error("RECOVERY_UNSAFE_PATH", "恢复目录不是普通目录。")


def _stamp(info, *, across_interfaces=False):
    # Match existing Windows evidence guards: path stat ctime and fstat ctime
    # can mean creation and NTFS change time respectively on CPython 3.12.
    # Birth time is used only across interfaces, full ctime within each one.
    time = info.st_birthtime_ns if os.name == "nt" and across_interfaces else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, time


def _read_bounded(path, limit, *, collect=False):
    """Bound size before read and check actual descriptor/entry identity after read."""
    info = _safe_file(path)
    if info.st_size > limit:
        raise _error("RECOVERY_LIMIT", "恢复文件超过允许大小。")
    digest, chunks, size = sha256(), [], 0
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if _stamp(opened, across_interfaces=True) != _stamp(info, across_interfaces=True):
            raise _error("RECOVERY_CHANGED", "恢复文件已变化，请重新读取。")
        while data := stream.read(min(1024 * 1024, limit + 1 - size)):
            size += len(data)
            if size > limit:
                raise _error("RECOVERY_LIMIT", "恢复文件超过允许大小。")
            digest.update(data)
            if collect:
                chunks.append(data)
        if _stamp(os.fstat(stream.fileno())) != _stamp(opened):
            raise _error("RECOVERY_CHANGED", "恢复文件读取中已变化。")
    if _stamp(_safe_file(path)) != _stamp(info) or size != info.st_size:
        raise _error("RECOVERY_CHANGED", "恢复文件读取后已变化。")
    return (size, digest.hexdigest(), b"".join(chunks) if collect else None)


def _relative_parts(value):
    if type(value) is not str or not value or len(value) > 4096 or "\\" in value or ":" in value:
        raise ValueError("unsafe path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value or any(p in ("", ".", "..") for p in path.parts):
        raise ValueError("unsafe path")
    if any(not p.isprintable() for p in path.parts) or not value.lower().endswith(".cad.json"):
        raise ValueError("unsafe path")
    return path.parts


@dataclass(frozen=True, slots=True)
class Entry:
    schema_version: int
    workspace_key: str
    document_id: str
    snapshot_id: str
    revision: int
    captured_utc: str
    project_name: str
    source_name: str
    original_key: str | None
    original_relative: str | None
    original_state: str
    original_sha256: str | None
    bytes: int
    payload_sha256: str

    @property
    def payload_name(self):
        return f"{self.document_id}-{self.snapshot_id}.cad.json"

    @property
    def manifest_name(self):
        return f"{self.document_id}.recovery.json"


@dataclass(frozen=True, slots=True)
class Scan:
    entries: tuple[Entry, ...] = ()
    invalid_count: int = 0
    incomplete_count: int = 0


def document_stamp(doc):
    # Selection and view changes are not drawing edits; do not write for them.
    return doc, id(doc.drawing), doc.revision, doc.project_path, doc.source_path, doc.dirty


class RecoveryStore:
    """One workspace's local-only records. The caller owns the workbench lock."""

    def __init__(self, workspace: Path, root: Path):
        self.workspace = workspace.resolve()
        self.key = workspace_key(self.workspace)
        # Root is explicitly injected or local application data, never a client parameter.
        self.root = root.absolute()
        self.directory = self.root / self.key
        self._owned = {}  # Only records created in this run can be retired automatically.
        if self.root.resolve().is_relative_to(self.workspace):
            raise _error("RECOVERY_UNSAFE_PATH", "恢复目录须在外部工具工作区之外。")

    def _folder(self, *, create=False):
        try:
            if self.root.resolve() != self.root:
                raise _error("RECOVERY_UNSAFE_PATH", "恢复根目录已变化。")
            if create:
                self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            _safe_dir(self.root)
            if self.root.resolve() != self.root or self.root.resolve().is_relative_to(self.workspace):
                raise _error("RECOVERY_UNSAFE_PATH", "恢复根目录已变化。")
            if create:
                self.directory.mkdir(exist_ok=True, mode=0o700)
            _safe_dir(self.directory)
            if self.directory.resolve() != self.directory:
                raise _error("RECOVERY_UNSAFE_PATH", "恢复工作区目录已变化。")
            return self.directory
        except FileNotFoundError:
            if create:
                raise _error("RECOVERY_IO", "无法建立恢复目录。") from None
            return None
        except (OSError, RuntimeError):
            raise _error("RECOVERY_IO", "无法访问恢复目录。") from None

    def _files(self, folder):
        files, total = [], 0
        for path in folder.iterdir():
            if len(files) >= MAX_FILES:
                raise _error("RECOVERY_LIMIT", "本机恢复记录数量达到上限；未删除或覆盖旧记录。")
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
            files.append(path)
        return files, total

    def _parse(self, path):
        try:
            _, _, raw = _read_bounded(path, MAX_MANIFEST, collect=True)
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=storage._unique_project_object)
            row = Entry(**value)
            if (type(row.schema_version) is not int or row.schema_version != _VERSION
                    or row.workspace_key != self.key
                    or not _match(_ID, row.document_id) or not _match(_ID, row.snapshot_id)
                    or row.manifest_name != path.name
                    or type(row.revision) is not int or row.revision < 0
                    or not isinstance(row.captured_utc, str) or len(row.captured_utc) > 40
                    or type(row.bytes) is not int or not 1 <= row.bytes <= MAX_PAYLOAD
                    or not _match(_SHA, row.payload_sha256)
                    or any(type(n) is not str or len(n) > 255 or (n and not n.isprintable())
                           or "/" in n or "\\" in n for n in (row.project_name, row.source_name))
                    or row.original_state not in ("unsaved", "missing", "known", "unknown")
                    or (row.original_key is not None and not _match(_SHA, row.original_key))
                    or (row.original_sha256 is not None and not _match(_SHA, row.original_sha256))
                    or (row.original_state == "known") != (row.original_sha256 is not None)
                    or (row.original_state == "unsaved") != (row.original_key is None)
                    or (row.original_relative is None and row.original_state in ("known", "missing"))):
                raise ValueError("invalid manifest")
            stamp = datetime.fromisoformat(row.captured_utc)
            if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
                raise ValueError("invalid time")
            if row.original_relative is not None:
                candidate = self.workspace.joinpath(*_relative_parts(row.original_relative))
                if (row.original_key != _path_key(candidate)
                        or row.original_state == "unsaved"):
                    raise ValueError("mismatched identity")
            return row
        except (ValueError, TypeError, KeyError, UnicodeError, OSError, RecursionError, OverflowError):
            raise _error("RECOVERY_INVALID", "恢复清单损坏、格式未知或不完整。") from None

    def scan(self):
        folder = self._folder()
        if folder is None:
            return Scan()
        try:
            files, _ = self._files(folder)
            entries, referenced, invalid = [], set(), 0
            for path in files:
                if _MANIFEST.fullmatch(path.name) is None:
                    continue
                try:
                    row = self._parse(path)
                    if _safe_file(folder / row.payload_name).st_size != row.bytes:
                        raise _error("RECOVERY_INVALID", "恢复工程长度不符。")
                except (OSError, WorkbenchError):
                    invalid += 1
                else:
                    entries.append(row)
                    referenced.add(row.payload_name)
            incomplete = sum((_PAYLOAD.fullmatch(p.name) is not None and p.name not in referenced)
                             or p.name.startswith(".engraving-") for p in files)
            if len(entries) > MAX_RECORDS:
                raise _error("RECOVERY_LIMIT", "恢复记录数量超限。")
            return Scan(tuple(sorted(entries, key=lambda e: (e.captured_utc, e.snapshot_id), reverse=True)),
                        invalid, incomplete)
        except OSError:
            raise _error("RECOVERY_IO", "无法扫描恢复记录。") from None

    def _origin_path(self, relative):
        parts = _relative_parts(relative)
        path = self.workspace
        _safe_dir(path)
        for part in parts[:-1]:
            path = path / part
            # Refuse linked directories; final file identity is checked by
            # _read_bounded. No manifest can introduce an external path.
            _safe_dir(path)
        return path / parts[-1]

    def _origin(self, path):
        if path is None:
            return None, None, "unsaved", None
        key = _path_key(path)
        if not path.is_relative_to(self.workspace):
            return key, None, "unknown", None
        relative = path.relative_to(self.workspace).as_posix()
        try:
            checked = self._origin_path(relative)
        except (ValueError, OSError, WorkbenchError):
            return key, None, "unknown", None
        try:
            _, digest, _ = _read_bounded(checked, MAX_PAYLOAD)
            return key, relative, "known", digest
        except FileNotFoundError:
            return key, relative, "missing", None
        except (OSError, WorkbenchError):
            return key, relative, "unknown", None

    def conflict(self, row):
        if row.original_state == "unsaved":
            return "未命名原工程"
        if row.original_relative is None:
            return "原文件在工作区外或身份未核对"
        try:
            path = self._origin_path(row.original_relative)
            _, digest, _ = _read_bounded(path, MAX_PAYLOAD)
        except FileNotFoundError:
            return "原文件目前不存在"
        except (OSError, WorkbenchError, ValueError):
            return "原文件状态未核实"
        if row.original_state == "missing":
            return "捕获时缺失的原文件现在存在"
        if row.original_state != "known":
            return "原文件存在；捕获时内容未核实"
        return ("与捕获时原文件内容一致（不代表恢复内容相同）"
                if digest == row.original_sha256 else "原文件内容已变化；必须另存新副本")

    def _current_entry(self, row):
        if (type(row) is not Entry or row.workspace_key != self.key
                or not _match(_ID, row.document_id) or not _match(_ID, row.snapshot_id)):
            raise _error("RECOVERY_CHANGED", "恢复记录身份或工作区不符。")
        folder = self._folder()
        if folder is None:
            raise _error("RECOVERY_CHANGED", "恢复记录已不在本机。")
        try:
            if self._parse(folder / row.manifest_name) != row:
                raise _error("RECOVERY_CHANGED", "恢复清单已替换，请重新读取。")
        except (OSError, WorkbenchError):
            raise _error("RECOVERY_CHANGED", "恢复清单已失效，请重新读取。") from None
        return folder

    def _verify_payload(self, folder, row):
        if _read_bounded(folder / row.payload_name, MAX_PAYLOAD)[:2] != (row.bytes, row.payload_sha256):
            raise _error("RECOVERY_CHANGED", "恢复工程摘要或长度不符。")

    def read(self, row):
        folder = self._current_entry(row)
        try:
            self._verify_payload(folder, row)
            drawing = storage.read_project(folder / row.payload_name)
            self._verify_payload(folder, row)
            self._current_entry(row)
            return drawing
        except OSError:
            raise _error("RECOVERY_IO", "无法读取恢复工程。") from None

    def _delete_payload(self, folder, row):
        # Only a fully identified, already retired previous generation can be removed.
        try:
            self._verify_payload(folder, row)
            (folder / row.payload_name).unlink()
        except (OSError, WorkbenchError):
            pass  # An orphan is never treated as a complete record or retried blindly.

    def checkpoint(self, commands):
        doc = commands.document
        stamp = document_stamp(doc)
        if not doc.dirty:
            return None
        if not _match(_ID, doc.id):
            raise _error("RECOVERY_INVALID", "当前工程身份无效。")
        drawing = doc.drawing

        def current():
            if document_stamp(commands.document) != stamp:
                raise _error("RECOVERY_CHANGED", "恢复期间当前工程已变化，未更新恢复记录。")

        folder = self._folder(create=True)
        try:
            files, total = self._files(folder)
            old = self._owned.get(doc.id)
            manifest = folder / f"{doc.id}.recovery.json"
            if old is not None:
                self._current_entry(old)
            elif os.path.lexists(manifest):
                raise _error("RECOVERY_CHANGED", "已存在未拥有的恢复清单，不覆盖。")
            if len(files) > MAX_FILES - 2 or total > MAX_STORE_BYTES - MAX_PAYLOAD - MAX_MANIFEST:
                raise _error("RECOVERY_LIMIT", "恢复空间或记录数量达到上限；旧记录保留。")
            if old is None and sum(_MANIFEST.fullmatch(p.name) is not None for p in files) >= MAX_RECORDS:
                raise _error("RECOVERY_LIMIT", "恢复记录已达上限；旧记录保留。")
            key, relative, original_state, original_sha = self._origin(doc.project_path)
            snap = uuid4().hex
            row_path = folder / f"{doc.id}-{snap}.cad.json"
            # First publish a unique ordinary workbench project. No manifest refers
            # to it until complete readback; a crash can leave only an ignored orphan.
            current()
            storage.save_project(drawing, row_path, before_publish=current)
            size, digest, _ = _read_bounded(row_path, MAX_PAYLOAD)
            if storage.read_project(row_path) != drawing or _read_bounded(row_path, MAX_PAYLOAD)[:2] != (size, digest):
                raise _error("RECOVERY_INVALID", "恢复工程读回与实际图纸不符。")
            row = Entry(_VERSION, self.key, doc.id, snap, doc.revision,
                        datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        _plain_name(doc.project_path), _plain_name(doc.source_path), key, relative,
                        original_state, original_sha, size, digest)
            encoded = json.dumps(asdict(row), ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
            raw = encoded.encode("utf-8")
            if len(raw) > MAX_MANIFEST:
                raise _error("RECOVERY_LIMIT", "恢复清单过大。")

            def before_manifest(temporary):
                current()
                self._folder()
                self._verify_payload(folder, row)
                if old is not None:
                    self._current_entry(old)
                elif os.path.lexists(manifest):
                    raise _error("RECOVERY_CHANGED", "同名恢复清单已出现，不覆盖。")
                if _read_bounded(temporary, MAX_MANIFEST, collect=True)[2] != raw:
                    raise _error("RECOVERY_INVALID", "临时恢复清单读回失败。")
                current()

            # Publication of the small manifest is the completion boundary.
            # If cleanup after publication fails, check whether this exact row
            # was installed, never delete its payload on an uncertain outcome.
            try:
                storage._atomic_write(manifest, lambda stream: stream.write(encoded),
                                      overwrite=old is not None, verify=before_manifest)
            except (OSError, WorkbenchError) as issue:
                try:
                    if self._parse(manifest) != row:
                        raise _error("RECOVERY_CHANGED", "恢复清单未完成。")
                    self._verify_payload(folder, row)
                except (OSError, WorkbenchError):
                    if isinstance(issue, WorkbenchError):
                        raise issue from None
                    raise _error("RECOVERY_IO", "恢复清单未完成；不修改原文件。") from None
            self._current_entry(row)
            self._owned[doc.id] = row
            if old is not None:
                self._delete_payload(folder, old)
            return row
        except OSError:
            raise _error("RECOVERY_IO", "无法写入完整恢复副本；不修改原文件。") from None

    def retire_owned(self, document_id):
        """Retire only this run's exact checkpoint after a known clean/discard decision."""
        row = self._owned.get(document_id)
        if row is None:
            return False
        try:
            folder = self._current_entry(row)
            (folder / row.manifest_name).unlink()
        except (WorkbenchError, OSError):
            return False    # Do not delete another generation; report persistent record on next scan.
        self._owned.pop(document_id, None)
        self._delete_payload(folder, row)
        return True

    def save_copy(self, row, destination: Path, *, confirm_current):
        """An explicitly chosen new file; never rebind or save the live Document."""
        folder = self._current_entry(row)
        drawing = self.read(row)
        try:
            target = destination.parent.resolve(strict=True) / destination.name
            if (target.is_relative_to(self.root) or target.is_relative_to(folder)
                    or (row.original_key is not None and _path_key(target) == row.original_key)):
                raise _error("RECOVERY_ORIGINAL", "请选择恢复目录和原工程之外的全新文件名。")
            if os.path.lexists(target):
                raise _error("OUTPUT_EXISTS", "目标已存在，请选择全新文件名。")

            def guard():
                confirm_current()
                self._current_entry(row)
                self._verify_payload(folder, row)
                if destination.parent.resolve(strict=True) != target.parent:
                    raise _error("RECOVERY_CHANGED", "另存目录已变化，请重新选择。")
                if os.path.lexists(target):
                    raise _error("OUTPUT_EXISTS", "目标已出现，请选择全新文件名。")
                confirm_current()

            guard()
            storage.save_project(drawing, target, before_publish=guard)
            try:
                if storage.read_project(target) != drawing:
                    raise WorkbenchError("RECOVERY_COPY_READBACK", "新副本已写入但读回不符，请检查新文件。")
            except WorkbenchError:
                raise _error("RECOVERY_COPY_READBACK", "新副本已写入但无法核实读回，请检查新文件。") from None
            return target
        except (OSError, RuntimeError):
            raise _error("RECOVERY_IO", "恢复副本另存失败，原文件未修改。") from None
