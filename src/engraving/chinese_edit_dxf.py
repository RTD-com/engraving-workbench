"""S30: separately authorized, no-replace CAD DXF handoff of a current task result."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
import stat
from time import monotonic
from uuid import uuid4

from ezdxf.filemanagement import dxf_stream_info
from ezdxf.lldxf.const import DXFError

from . import chinese_drawing_task, selection_candidates, storage
from .cam import canonical_digest
from .chinese_edit_task import Context, _epoch, _identifier
from .document import Drawing, WorkbenchError
from .geometry import (Arc, Circle, Geometry, Line, Polyline, Vertex, arc_span, bulge_span,
                       bounds_of, geometry_dict, geometry_type)

FORMAT = "dxf-r12"
MAX_FILENAME_CHARS = 120
MAX_ENTITY_IDS = 12  # S30 has at most one explicit target in each of twelve steps.
MAX_POLYLINE_VERTICES = 64
MAX_DXF_BYTES = 256 * 1024
_PREVIEW_SECONDS = 300
_WINDOWS = os.name == "nt"
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT


def _error(code, message):
    return WorkbenchError(code, message)


def filename_argument(name):
    if (type(name) is not str or not 5 <= len(name) <= MAX_FILENAME_CHARS or not name.isprintable()
            or name != name.strip() or name.startswith(".") or not name.lower().endswith(".dxf")
            or name[:-4].endswith((" ", ".")) or any(c in name for c in '<>:"/\\|?*')
            or name.split(".", 1)[0].rstrip(" ").upper() in storage._WINDOWS_DEVICE_STEMS | {"COM0", "LPT0", "CLOCK$"}
            or len(name.encode("utf-8")) > 240):
        raise _error("INVALID_DXF_FILENAME", "只接受工作区根的普通 .dxf 文件名，不接受路径、别名或设备名称。")
    return name


def _plain(info, *, directory=False):
    check = stat.S_ISDIR if directory else stat.S_ISREG
    return (check(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & _REPARSE)
            and info.st_ino != 0 and (directory or info.st_nlink == 1))


def _object_key(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


def _state(info, *, across_interfaces=False):
    # Match the repo's native Windows reference rule: lstat/fstat can report
    # unlike change times. Compare creation across interfaces, each ctime within.
    timestamp = info.st_birthtime_ns if _WINDOWS and across_interfaces else info.st_ctime_ns
    return (*_object_key(info), info.st_size, info.st_mtime_ns, timestamp, info.st_nlink,
            getattr(info, "st_file_attributes", 0) & _REPARSE)


def _workspace_paths(root):
    return (*reversed(root.parents), root)


def _root_key(root):
    try:
        identities = []
        for part in _workspace_paths(root):
            info = part.lstat()
            if not _plain(info, directory=True):
                raise _error("INVALID_DXF_WORKSPACE", "工作区或其上层包含链接、重解析点或非普通目录。")
            identities.append(_object_key(info))
        return tuple(identities)
    except OSError as error:
        raise _error("INVALID_DXF_WORKSPACE", "不能核对工作区目录身份。") from error


@dataclass(frozen=True, slots=True)
class Workspace:
    path: Path
    identities: tuple

    @classmethod
    def capture(cls, path):
        root = Path(path)
        if not root.is_absolute() or ".." in root.parts or (_WINDOWS and root.drive.startswith("\\\\")):
            raise _error("INVALID_DXF_WORKSPACE", "须使用已经连接的普通本地工作区。")
        return cls(root, _root_key(root))

    def assert_current(self):
        if _root_key(self.path) != self.identities:
            raise _error("DXF_WORKSPACE_CHANGED", "工作区目录已被替换，无法使用旧的导出授权。")


@contextmanager
def _pin_windows(path):
    """Keep ancestor directory handles open without FILE_SHARE_DELETE."""
    from ctypes import WinDLL, WinError, c_void_p, get_last_error, wintypes
    kernel = WinDLL("kernel32", use_last_error=True)
    create, close = kernel.CreateFileW, kernel.CloseHandle
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    read_attributes, share_read_write, open_existing = 0x0080, 0x0003, 3
    directory_no_reparse = 0x02000000 | 0x00200000
    handle = create(str(path), read_attributes, share_read_write, None, open_existing, directory_no_reparse, None)
    if handle == c_void_p(-1).value:
        raise WinError(get_last_error())
    try:
        yield
    finally:
        close(handle)


class OpenWorkspace:
    def __init__(self, workspace, fd):
        self.workspace, self.fd = workspace, fd

    def assert_current(self):
        self.workspace.assert_current()
        if self.fd is not None and _object_key(os.fstat(self.fd)) != self.workspace.identities[-1]:
            raise _error("DXF_WORKSPACE_CHANGED", "打开的工作区句柄已不是原目录。")

    def stat(self, name):
        if self.fd is None:
            return (self.workspace.path / name).lstat()
        return os.stat(name, dir_fd=self.fd, follow_symlinks=False)

    def open(self, name, flags, mode=0o600):
        flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        if self.fd is None:
            return os.open(self.workspace.path / name, flags, mode)
        return os.open(name, flags, mode, dir_fd=self.fd)

    def absent(self, name):
        self.assert_current()
        try:
            self.stat(name)
        except FileNotFoundError:
            return
        raise _error("OUTPUT_EXISTS", "目标已有文件、目录或链接；请选择新名称。")

    def install(self, temporary, filename):
        if self.fd is None:
            storage._install_new_file(self.workspace.path / temporary, self.workspace.path / filename)
        else:
            storage._install_new_file(temporary, filename, directory_fd=self.fd)

    def cleanup_owned(self, temporary, owner):
        try:
            if self.fd is None:
                self.assert_current()
            info = self.stat(temporary)
            if _object_key(info) != owner or getattr(info, "st_file_attributes", 0) & _REPARSE:
                return False
            # The temporary link itself is the only object ever removed here.
            if self.fd is None:
                (self.workspace.path / temporary).unlink()
            else:
                os.unlink(temporary, dir_fd=self.fd)
        except FileNotFoundError:
            return True
        except (OSError, WorkbenchError):
            return False
        return True


@contextmanager
def _open_workspace(workspace):
    try:
        with ExitStack() as stack:
            paths = _workspace_paths(workspace.path)
            if _WINDOWS:
                for path, identity in zip(paths, workspace.identities, strict=True):
                    stack.enter_context(_pin_windows(path))
                    info = path.lstat()
                    if not _plain(info, directory=True) or _object_key(info) != identity:
                        raise _error("DXF_WORKSPACE_CHANGED", "工作区在打开时被替换。")
                fd = None
            else:
                if not (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
                        and {os.open, os.stat, os.link, os.unlink} <= os.supports_dir_fd):
                    raise _error("INVALID_DXF_WORKSPACE", "当前平台不能固定目录句柄并落实不覆盖策略。")
                directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                fd = None
                for path, identity in zip(paths, workspace.identities, strict=True):
                    fd = (os.open(path, directory_flags) if fd is None
                          else os.open(path.name, directory_flags, dir_fd=fd))
                    stack.callback(os.close, fd)
                    if _object_key(os.fstat(fd)) != identity:
                        raise _error("DXF_WORKSPACE_CHANGED", "工作区在打开时被替换。")
            directory = OpenWorkspace(workspace, fd)
            directory.assert_current()
            yield directory
    except OSError as error:
        raise _error("DXF_WORKSPACE_IO", "无法固定工作区目录或完成对应的文件操作。") from error


@dataclass(frozen=True, slots=True)
class FileBytes:
    path_state: tuple
    handle_state: tuple
    raw: bytes
    digest: str

    def assert_current(self, directory, name):
        directory.assert_current()
        before = directory.stat(name)
        descriptor = directory.open(name, os.O_RDONLY)
        try:
            opened = os.fstat(descriptor)
            if (not _plain(before) or not _plain(opened) or _state(before) != self.path_state
                    or _state(opened) != self.handle_state
                    or _state(before, across_interfaces=True) != _state(opened, across_interfaces=True)
                    or _state(directory.stat(name)) != self.path_state):
                raise _error("DXF_OUTPUT_CHANGED", "交接 DXF 已被替换或在读取中改变。")
            directory.assert_current()
        finally:
            os.close(descriptor)


def _read_file(directory, name):
    directory.assert_current()
    try:
        visible = directory.stat(name)
        if not _plain(visible) or not 0 < visible.st_size <= MAX_DXF_BYTES:
            raise _error("DXF_OUTPUT_CHANGED", "交接须为原来的有限大小普通 DXF，不能是链接。")
        with os.fdopen(directory.open(name, os.O_RDONLY), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not _plain(opened) or _state(visible, across_interfaces=True) != _state(opened, across_interfaces=True):
                raise _error("DXF_OUTPUT_CHANGED", "交接 DXF 在打开时被替换。")
            raw = stream.read(MAX_DXF_BYTES + 1)
            if len(raw) != visible.st_size or _state(os.fstat(stream.fileno())) != _state(opened):
                raise _error("DXF_OUTPUT_CHANGED", "交接 DXF 在读取时改变。")
        evidence = FileBytes(_state(visible), _state(opened), raw, sha256(raw).hexdigest())
        evidence.assert_current(directory, name)
        return evidence
    except OSError as error:
        raise _error("DXF_OUTPUT_CHANGED", "找不到同一份可读的交接 DXF 文件。") from error


def _publish(directory, name, payload, guard):
    """Publish known bytes atomically. Return the object identity even if cleanup cannot finish."""
    directory.absent(name)
    temporary = f".engraving-s30-{uuid4().hex}.tmp"
    owner, written, cleaned = None, False, False
    try:
        descriptor = directory.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL)
        try:
            with os.fdopen(descriptor, "w+b", closefd=False) as stream:
                created = os.fstat(descriptor)
                owner = _object_key(created)
                if not _plain(created):
                    raise _error("DXF_EXPORT_IO", "不能建立本次导出独占的普通临时文件。")
                stream.write(payload)
                stream.flush()
                os.fsync(descriptor)
                stream.seek(0)
                if stream.read(MAX_DXF_BYTES+1) != payload:
                    raise _error("DXF_EXPORT_IO", "临时文件与已确认的 DXF 字节不符。")
        finally:
            os.close(descriptor)
        # Windows may finalize mtime when the last writer closes. Check the
        # actual staged file again through a stable read handle, not old mtime.
        staged = _read_file(directory, temporary)
        if staged.path_state[:3] != owner or staged.raw != payload:
            raise _error("DXF_EXPORT_IO", "本次导出临时文件不再是已确认字节。")
        guard()  # Validate approval at the boundary, before the final identity check and atomic install.
        directory.absent(name)
        check = directory.stat(temporary)
        if not _plain(check) or _state(check) != staged.path_state:
            raise _error("DXF_EXPORT_IO", "本次导出临时文件在提交前被替换或改变。")
        directory.install(temporary, name)  # Actual no-replace check is this atomic operation.
        written = True
    except FileExistsError as error:
        raise _error("OUTPUT_EXISTS", "同名目标已出现，未替换该文件。") from error
    except OSError as error:
        raise _error("DXF_EXPORT_IO", "无法用不覆盖方式发布本次 DXF。") from error
    finally:
        if owner is not None:
            cleaned = directory.cleanup_owned(temporary, owner)
    return owner, written, cleaned


def _bulge_midpoint_representable(first: Vertex, second: Vertex) -> bool:
    # An oriented bulge gives the true arc midpoint analytically (also for a
    # major arc). Exact arithmetic tests whether its sagitta survives the
    # drawing coordinates; the rational midpoint is not written to DXF.
    x, y = map(Fraction, first.xy)
    dx, dy = Fraction(second.x) - x, Fraction(second.y) - y
    half_bulge = Fraction(first.bulge) / 2
    mx, my = x + dx / 2 + dy * half_bulge, y + dy / 2 - dx * half_bulge
    ex, ey = Fraction(float(mx)) - mx, Fraction(float(my)) - my
    cross_error = dx * ey - dy * ex
    cross_sagitta = -half_bulge * (dx * dx + dy * dy)
    # A deliberately conservative representation gate, not an export tolerance:
    # the stored vertices and bulges must still round-trip exactly.
    return 16 * abs(cross_error) <= abs(cross_sagitta)


def geometry_problem(geometry: Geometry) -> str | None:
    """A refusal reason for the shared desktop and Commands CAD scope."""
    if isinstance(geometry, Arc):
        if not 0 < abs(geometry.end_angle-geometry.start_angle) < 360:
            return "零扫角、整周或超周圆弧不在交接范围。"
    elif isinstance(geometry, Polyline):
        if geometry.closed or not 2 <= len(geometry.vertices) <= MAX_POLYLINE_VERTICES:
            return f"只交接 2–{MAX_POLYLINE_VERTICES} 个顶点的原生开口二维多段线。"
        if geometry.vertices[-1].bulge != 0:
            return "开口多段线末顶点没有出边，凸度必须为零。"
        if geometry.vertices[0].xy == geometry.vertices[-1].xy:
            return "开口多段线首尾不能重合。"
        for segment, (first, second) in enumerate(geometry.segments(), 1):
            if first.xy == second.xy:
                return f"多段线第 {segment} 段的相邻顶点重合。"
            if first.bulge:
                try:
                    if not _bulge_midpoint_representable(first, second):
                        return f"多段线第 {segment} 段凸度在当前坐标精度下不能保真。"
                except (OverflowError, ValueError):
                    return f"多段线第 {segment} 段凸度在当前坐标精度下不能保真。"
        try:
            storage._check_r12_geometry(geometry)
        except ValueError as error:
            return str(error)
    elif not isinstance(geometry, (Line, Circle)):
        return "不是已支持的原生二维直线、圆、真圆弧或开口直弧多段线。"
    return None


def _polyline_segments(geometry: Polyline) -> list[dict]:
    rows = []
    for index, (first, second) in enumerate(geometry.segments()):
        row = {"segment_index": index, "kind": "arc" if first.bulge else "line",
               "start_mm": list(first.xy), "end_mm": list(second.xy), "bulge": first.bulge}
        if first.bulge:
            # The shared scope and the strict independent reader both validate
            # this nonzero bulge before reporting any segment.
            row.update(xy_direction="ccw" if first.bulge > 0 else "cw",
                       sweep_deg=bulge_span(first, second).sweep)
        rows.append(row)
    return rows


def _subset(commands, result, ids):
    if (type(ids) is not list or not 1 <= len(ids) <= MAX_ENTITY_IDS
            or any(not selection_candidates.valid_id(key) for key in ids) or len(set(ids)) != len(ids)):
        raise _error("INVALID_DXF_SCOPE", "请明确给出不重复的本次结果对象 ID，不自动导出全图。")
    wanted = set(ids)
    if not wanted <= {row["entity_id"] for row in result["entities"]}:
        raise _error("INVALID_DXF_SCOPE", "只允许导出此次已确认并核对结果中的对象。")
    source = commands.document.drawing
    entities = tuple(entity for entity in source.entities if entity.id in wanted)
    if len(entities) != len(ids):
        raise _error("DXF_RESULT_CHANGED", "本次结果对象未完整对应到当前图纸。")
    commands._require_editable(commands.document, list(entities))
    for entity in entities:
        if problem := geometry_problem(entity.geometry):
            raise _error("UNSUPPORTED_DXF_GEOMETRY", f"对象 {entity.id}：{problem}")
    names = {"0", *(entity.layer.casefold() for entity in entities)}
    layers = tuple(layer for layer in source.layers if layer.name.casefold() in names)
    return Drawing(layers, entities)


def _declared_header(raw):
    # Only the literal text HEADER establishes the file's version. The normal
    # DXF parser can default a missing version to R12; that is not evidence.
    lines = raw.splitlines()
    if len(lines) % 2:
        raise ValueError("DXF 文本头无法按代码与值配对。")
    pairs = iter(zip(lines[::2], lines[1::2], strict=True))
    header = False
    declarations = []
    for code, value in pairs:
        code, value = code.strip(), value.strip()
        if (code, value) == (b"0", b"SECTION"):
            kind, text = next(pairs)
            if (kind.strip(), text.strip()) != (b"2", b"HEADER") or header:
                break
            header = True
        elif header and (code, value) == (b"0", b"ENDSEC"):
            if declarations == [(b"1", b"AC1009")]:
                return
            break
        elif header and (code, value) == (b"9", b"$ACADVER"):
            kind, text = next(pairs)
            declarations.append((kind.strip(), text.strip()))
        elif header and (code, value) == (b"9", b"$INSUNITS"):
            raise ValueError("本阶段核定的 R12 文件不含内嵌单位字段。")
    raise ValueError("未找到唯一、明确声明 AC1009 的真实 HEADER。")


def _file_report(raw, name, expected):
    if not 0 < len(raw) <= MAX_DXF_BYTES:
        raise _error("DXF_OUTPUT_LIMIT", "交接 DXF 超过本阶段允许的字节范围。")
    try:
        _declared_header(raw)
        info = dxf_stream_info(StringIO(raw.decode("latin1"), newline=None))
        if info.version != "AC1009" or info.insert_units != 0:
            raise ValueError("真实头段不是无内嵌单位的 R12 / AC1009。")
        # Parser only sees these already-pinned bytes; it never opens the path again.
        with storage._dxf_input(Path(name), errors="strict", snapshot=raw) as source:
            if source.dxfversion != "AC1009" or source.header.get("$INSUNITS", 0) != 0:
                raise ValueError("实际读取版本或单位声明与已核定条件不同。")
            if storage._r12_paperspace_count(source):
                raise ValueError("交接不含图纸空间实体。")
            model = source.modelspace()
            if len(model) != len(expected.entities):
                raise ValueError("实际模型空间实体数不同。")
            layers = storage._dxf_layers(source)
            expected_layers = {row.name.casefold(): row for row in expected.layers}
            if [key for key in layers if key in expected_layers] != list(expected_layers):
                raise ValueError("实际图层顺序不同。")
            if any(layers.get(key) != layer for key, layer in expected_layers.items()):
                raise ValueError("实际图层或其色号/状态不同。")
            entities = []
            for index, (item, prior) in enumerate(zip(model, expected.entities, strict=True)):
                if (item.dxftype() != geometry_type(prior.geometry) or item.dxf.layer != prior.layer
                        or item.dxf.color != prior.color or item.dxf.get("invisible", 0)):
                    raise ValueError(f"模型空间 #{index+1} 的真实类型、图层、色号或可见性不同。")
                if isinstance(prior.geometry, Polyline) and item.dxf.flags != 0:
                    raise ValueError(f"模型空间 #{index+1} 不是普通开口 R12 多段线。")
                geometry = storage._geometry(item, 1.0, None, 0, ellipse_arc=False, exact_r12=True)
                if geometry != prior.geometry:
                    raise ValueError(f"模型空间 #{index+1} 的坐标、顺序或真实弧参数不同。")
                row = {"entity_id": prior.id, "modelspace_index": index, "layer": item.dxf.layer, "color": item.dxf.color,
                       "geometry": {"type": item.dxftype(), **geometry_dict(geometry)}}
                if isinstance(geometry, Arc):
                    arc = arc_span(geometry)
                    row["arc"] = {"xy_direction": "ccw", "sweep_deg": arc.sweep,
                                  "start_mm": list(arc.at(arc.start)), "end_mm": list(arc.at(arc.start+arc.sweep))}
                elif isinstance(geometry, Polyline):
                    # Equality above is exact, including open flag, original
                    # vertex order and every signed vertex bulge.
                    row["polyline_segments"] = _polyline_segments(geometry)
                entities.append(row)
            return {"dxf_version": "AC1009", "space": "modelspace", "units": "mm", "unit_basis": "explicit",
                    "embedded_units": None, "modelspace_entity_count": len(entities), "source_ids_in_file": False,
                    "layers": [layers[key].as_dict() for key in expected_layers], "entities": entities}
    except (ValueError, TypeError, OverflowError, DXFError, WorkbenchError, StopIteration) as error:
        raise _error("DXF_HANDOFF_VERIFY_FAILED", f"独立读取交接 DXF 未通过：{error}") from error


@dataclass(frozen=True, slots=True)
class Draft:
    id: str
    digest: str
    context: Context
    workspace: Workspace
    result_id: str
    result_hash: str
    filename: str
    entity_ids: tuple[str, ...]
    scope_hash: str
    raw: bytes
    file_hash: str
    expires: float


@dataclass(frozen=True, slots=True)
class Receipt:
    id: str
    draft: Draft
    path_state: tuple
    handle_state: tuple


class Workflow:
    def __init__(self, *, drawing_result=False):
        self._drawing_result = drawing_result
        self._preview_scope = "chinese_drawing_dxf_preview" if drawing_result else "chinese_edit_dxf_preview"
        self._result_scope = "chinese_drawing_dxf_result" if drawing_result else "chinese_edit_dxf_result"
        self.draft: Draft | None = None
        self._confirming: Draft | None = None
        self.receipt: Receipt | None = None
        self._generation = 0

    def invalidate(self, doc):
        if self.draft is not None and not self.draft.context.matches(doc):
            self.draft = None
        if self._confirming is not None and not self._confirming.context.matches(doc):
            self._confirming = None
        if self.receipt is not None and not self.receipt.draft.context.matches(doc):
            self.receipt = None

    @staticmethod
    def _same_draft(draft, preview_id, digest):
        return draft is not None and draft.id == preview_id and draft.digest == digest

    def dismiss_preview(self, preview_id, digest):
        # A desktop view owns its exact ticket, not the most recent global preview.
        if self._same_draft(self.draft, preview_id, digest):
            self.draft = None
        if self._same_draft(self._confirming, preview_id, digest):
            self._confirming = None

    def preview_is_current(self, commands, preview_id, digest):
        draft = self.draft
        return bool(self._same_draft(draft, preview_id, digest)
                    and monotonic() < draft.expires and draft.context.matches(commands.document)
                    and self._receipt_source_is_current(commands, draft))

    def matches_displayed_preview(self, report):
        """Check the public report shown by the UI against this exact ticket, including the private workspace binding."""
        draft = self.draft
        if not self._same_draft(draft, report.get("export_preview_id"), report.get("export_hash")):
            return False
        public = {k: v for k, v in report.items() if k not in ("export_preview_id", "export_hash")}
        return canonical_digest(public | {"workspace_identity": draft.workspace.identities,
                                          "workspace_path": str(draft.workspace.path)}) == draft.digest

    def receipt_is_current(self, commands, export_id, file_hash):
        # This is only receipt authority, not a claim about current on-disk bytes.
        entry = self.receipt
        return bool(entry is not None and entry.id == export_id and entry.draft.file_hash == file_hash
                    and entry.draft.context.matches(commands.document)
                    and self._receipt_source_is_current(commands, entry.draft))

    def _receipt_source_is_current(self, commands, draft):
        if not self._drawing_result:
            return commands._chinese_edit_result_is_current(draft.result_id, draft.result_hash)
        try:
            self._current(commands, draft.context, draft.result_id, draft.result_hash)
            return True
        except WorkbenchError:
            return False

    def _current(self, commands, context, result_id, result_hash):
        if self._drawing_result:
            result = commands.read_chinese_drawing_result(result_id, result_hash, context.document.id,
                                                          context.revision, context.selection_epoch)
            if (result.get("scope") != chinese_drawing_task.SCOPE or result.get("applied") is not True
                    or result.get("readback_status") != "current"):
                raise _error("DXF_RESULT_CHANGED", "不是当前已核实的中文绘制定稿。")
        else:
            result = commands.read_chinese_edit_result(result_id, result_hash, context.document.id,
                                                       context.revision, context.selection_epoch)
        if not context.matches(commands.document):
            raise _error("DXF_RESULT_CHANGED", "交接时原结果与当前工程不再一致。")
        return result

    def _target(self, commands, result, ids):
        if not self._drawing_result:
            return _subset(commands, result, ids)
        rows = result.get("entities")
        if (type(ids) is not list or type(rows) is not list or not 1 <= len(rows) <= MAX_ENTITY_IDS
                or any(type(row) is not dict or row.get("type") not in ("LINE", "CIRCLE") for row in rows)
                or ids != [row.get("id") for row in rows]):
            raise _error("INVALID_DXF_SCOPE", "须按定稿顺序明确给出本批全部实际直线／圆 ID，不得遗漏、增添或换序。")
        target = _subset(commands, {"entities": [{"entity_id": key} for key in ids]}, ids)
        actual = [{"index": idx, **entity.as_dict(), "bounds_mm": bounds_of(entity.geometry).as_dict()}
                  for idx, entity in enumerate(target.entities)]
        if actual != rows:
            raise _error("DXF_RESULT_CHANGED", "实际原生几何、图层或绘制顺序不再对应这份中文定稿。")
        return target

    def preview(self, commands, workspace, result_id, result_hash, filename, entity_ids, format,
                document_id, expected_revision, expected_selection_epoch):
        name = filename_argument(filename)
        if type(format) is not str or format != FORMAT:
            raise _error("UNSUPPORTED_DXF_FORMAT", "本阶段只接受精确指定的 dxf-r12。")
        context = Context.capture(commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch)))
        result = self._current(commands, context, result_id, result_hash)
        target = self._target(commands, result, entity_ids)
        directory = Workspace.capture(workspace)
        with _open_workspace(directory) as opened:
            opened.absent(name)
        self._generation += 1
        generation = self._generation
        self.draft = None
        raw = storage._r12_bytes(target)
        checked = _file_report(raw, name, target)
        file_hash = sha256(raw).hexdigest()
        self._current(commands, context, result_id, result_hash)
        with _open_workspace(directory) as opened:
            opened.absent(name)
        if generation != self._generation:
            raise _error("DXF_PREVIEW_UNAVAILABLE", "已有更新的交接预检。")
        public = {"scope": self._preview_scope, "schema_version": 1, **context.report(),
                  "result_id": result_id, "result_hash": result_hash, "format": FORMAT, "filename": name,
                  "entity_ids": [entity.id for entity in target.entities], "planned_file_sha256": file_hash,
                  "bytes_planned": len(raw), "format_check": checked, "confirmation_required": True,
                  "expires_in_seconds": _PREVIEW_SECONDS, "writes_files": False}
        digest = canonical_digest(public | {"workspace_identity": directory.identities, "workspace_path": str(directory.path)})
        self.draft = Draft(uuid4().hex, digest, context, directory, result_id, result_hash, name, tuple(public["entity_ids"]),
                           canonical_digest(checked), raw, file_hash, monotonic()+_PREVIEW_SECONDS)
        return {**public, "export_preview_id": self.draft.id, "export_hash": digest}

    def _receipt_report(self, entry, evidence, readback, *, writes_files):
        draft = entry.draft
        return {"scope": self._result_scope, "schema_version": 1, **draft.context.report(),
                "result_id": draft.result_id, "result_hash": draft.result_hash, "format": FORMAT, "filename": draft.filename,
                "export_id": entry.id, "export_hash": draft.digest, "file_sha256": evidence.digest,
                "bytes_written": len(evidence.raw), "entity_ids": list(draft.entity_ids),
                "status": "written", "readback_status": "verified", "writes_files": writes_files, "readback": readback}

    def confirm(self, commands, workspace, result_id, result_hash, filename, export_preview_id, export_hash,
                document_id, expected_revision, expected_selection_epoch, confirmed):
        if type(confirmed) is not bool:
            raise _error("INVALID_ARGUMENT", "confirmed 必须是布尔值。")
        if not confirmed:
            raise _error("CONFIRMATION_REQUIRED", "图纸编辑的确认不许可输出文件；请单独确认本次 DXF 交接。")
        name = filename_argument(filename)
        if not _identifier(export_preview_id) or not selection_candidates.valid_hash(export_hash):
            raise _error("INVALID_ARGUMENT", "需给同一交接预检的有效标识和摘要。")
        doc = commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch))
        draft = self.draft
        if draft is None or draft.id != export_preview_id or monotonic() >= draft.expires or not draft.context.matches(doc):
            raise _error("DXF_PREVIEW_UNAVAILABLE", "交接预检不存在、已被替换、已使用或过期。")
        if (draft.digest != export_hash or draft.result_id != result_id or draft.result_hash != result_hash
                or draft.filename != name or draft.workspace.path != Path(workspace)):
            raise _error("DXF_PREVIEW_MISMATCH", "工作区、文件名、图纸结果或预检摘要与已审阅内容不同。")
        self.draft = None
        self._generation += 1
        self._confirming = draft
        try:
            return self._confirm(commands, draft, self._generation)
        finally:
            if self._confirming is draft:
                self._confirming = None

    def _confirm(self, commands, draft, generation):
        name, result_id, result_hash = draft.filename, draft.result_id, draft.result_hash
        original = self._current(commands, draft.context, result_id, result_hash)
        expected = self._target(commands, original, list(draft.entity_ids))
        verified = _file_report(draft.raw, name, expected)
        if canonical_digest(verified) != draft.scope_hash or sha256(draft.raw).hexdigest() != draft.file_hash:
            raise _error("DXF_PREVIEW_MISMATCH", "原几何或试写字节与已审阅预检不同。")

        def guard():
            self._current(commands, draft.context, result_id, result_hash)
            if generation != self._generation or monotonic() >= draft.expires:
                raise _error("DXF_PREVIEW_UNAVAILABLE", "已有新的交接预检或本次授权已过期。")

        def publish_guard():
            guard()
            if self._confirming is not draft:
                raise _error("DXF_PREVIEW_UNAVAILABLE", "本次交接确认在文件发布前被取消。")

        owner = None
        written = False
        try:
            with _open_workspace(draft.workspace) as directory:
                owner, written, cleaned = _publish(directory, name, draft.raw, publish_guard)
                if not cleaned:
                    raise _error("DXF_EXPORT_IO", "已发布但不能确认本次临时物已安全清理。")
                evidence = _read_file(directory, name)
                if evidence.path_state[:3] != owner or evidence.digest != draft.file_hash:
                    raise _error("DXF_OUTPUT_CHANGED", "发布后路径已不是本次确认写入的真实文件。")
                actual = _file_report(evidence.raw, name, expected)
                if canonical_digest(actual) != draft.scope_hash:
                    raise _error("DXF_HANDOFF_VERIFY_FAILED", "真实读回与已确认预检不一致。")
                guard()
                evidence.assert_current(directory, name)
        except (OSError, WorkbenchError) as error:
            if isinstance(error, OSError):
                error = _error("DXF_OUTPUT_CHANGED", "交接文件在最终核查时不可访问。")
            if not written:
                raise error
            # A completed publication cannot be rolled back or misreported as a failed edit.
            return {"scope": self._result_scope, "schema_version": 1, **draft.context.report(),
                    "result_id": result_id, "result_hash": result_hash, "format": FORMAT, "filename": name,
                    "status": "written", "readback_status": "unavailable", "writes_files": True, "export_id": None,
                    "export_hash": draft.digest, "file_sha256": None, "planned_file_sha256": draft.file_hash,
                    "readback_error": {"code": error.code, "message": str(error)}}
        entry = Receipt(uuid4().hex, draft, evidence.path_state, evidence.handle_state)
        self.receipt = entry
        return self._receipt_report(entry, evidence, actual, writes_files=True)

    def read(self, commands, workspace, result_id, result_hash, filename, export_id, file_sha256,
             document_id, expected_revision, expected_selection_epoch):
        name = filename_argument(filename)
        if not _identifier(export_id) or not selection_candidates.valid_hash(file_sha256):
            raise _error("INVALID_ARGUMENT", "需给真实发布后领取的交接标识和文件 SHA-256。")
        doc = commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch))
        entry = self.receipt
        if entry is None or entry.id != export_id or not entry.draft.context.matches(doc):
            raise _error("DXF_RESULT_UNAVAILABLE", "没有这次交接在当前工程与修订的真实读回。")
        draft = entry.draft
        if (draft.result_id != result_id or draft.result_hash != result_hash or draft.filename != name
                or draft.file_hash != file_sha256 or draft.workspace.path != Path(workspace)):
            raise _error("DXF_RESULT_MISMATCH", "指定的工作区、名称、原结果或实际文件哈希不匹配。")
        original = self._current(commands, draft.context, result_id, result_hash)
        expected = self._target(commands, original, list(draft.entity_ids))
        with _open_workspace(draft.workspace) as directory:
            evidence = _read_file(directory, name)
            if (evidence.path_state != entry.path_state or evidence.handle_state != entry.handle_state
                    or evidence.digest != file_sha256):
                raise _error("DXF_OUTPUT_CHANGED", "交接文件字节、句柄或文件名身份已改变。")
            actual = _file_report(evidence.raw, name, expected)
            self._current(commands, draft.context, result_id, result_hash)
            if self.receipt is not entry or canonical_digest(actual) != draft.scope_hash:
                raise _error("DXF_RESULT_MISMATCH", "真实模型空间结果与原交接证据不同。")
            try:
                evidence.assert_current(directory, name)
            except OSError as error:
                raise _error("DXF_OUTPUT_CHANGED", "交接文件在最终核查时被替换。") from error
        return self._receipt_report(entry, evidence, actual, writes_files=False)
