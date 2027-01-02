"""One request per connection on a workspace-scoped, same-user Qt socket."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from re import fullmatch
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .bridge_diagnostics import safe_activity
from . import PRODUCT_NAME
from .document import WorkbenchError
from .handoff_context import workspace_key

if TYPE_CHECKING:
    from .commands import Commands

BRIDGE_READY = "engraving-bridge-ready "
_FRAME_LIMIT = 16 * 1024 * 1024
_READER_TIMEOUT_MS = 20_000
log = logging.getLogger(__name__)


def socket_name(workspace: Path) -> str:
    return workspace_key(workspace)


def installed_build():
    """Optional version identity, never a credential or authorization."""
    value = os.environ.get("ENGRAVING_INSTALLED_BUILD")
    if value is not None and fullmatch(r"[0-9a-f]{64}", value) is None:
        raise WorkbenchError("BUILD_MISMATCH", "已安装构建身份不可核对。")
    return value


def error_reply(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _response_envelope(response: object) -> bool:
    if type(response) is not dict or type(response.get("ok")) is not bool:
        return False
    if response["ok"]:
        return response.keys() == {"ok", "result"} and type(response["result"]) is dict
    error = response.get("error")
    return (response.keys() == {"ok", "error"} and type(error) is dict
            and error.keys() == {"code", "message"} and type(error["code"]) is str
            and fullmatch(r"[A-Z][A-Z0-9_]{0,63}", error["code"]) is not None
            and type(error["message"]) is str)


def _trial_identity(response: object, expected_workspace_key: str) -> tuple[str, str] | None:
    result = response.get("result") if type(response) is dict and response.get("ok") is True else None
    if (type(result) is not dict or result.get("local_confirmation_required") is not True
            or result.get("workspace_key") != expected_workspace_key):
        return None
    key, digest = result.get("preview_id"), result.get("plan_hash")
    if (type(key) is str and fullmatch(r"[a-f0-9]{32}", key)
            and type(digest) is str and fullmatch(r"[a-f0-9]{64}", digest)):
        return key, digest
    return None


class LocalCommandServer(QObject):
    listening_changed = Signal(bool)
    # A completed response, not a persistent session or authenticated client.
    activity_changed = Signal(str)
    # The actually observed short local request, never a claimed Codex identity.
    session_changed = Signal(str)

    def __init__(self, commands: Commands, workspace: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.commands = commands
        self._installed_build = installed_build()
        self.workspace = workspace.resolve()
        if not self.workspace.is_dir():
            raise WorkbenchError("INVALID_WORKSPACE", "找不到项目目录。")
        self.lock = QLockFile(str(self.workspace / ".engraving.lock"))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            if self.lock.error() == QLockFile.LockError.LockFailedError:
                raise WorkbenchError("APP_ALREADY_RUNNING", f"这个项目已经打开了一个 {PRODUCT_NAME} 窗口。")
            raise WorkbenchError("PIPE_UNAVAILABLE", "无法在项目目录建立本地连接锁。")
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connect)
        self.buffers: dict[QLocalSocket, bytearray] = {}
        # A set prevents reentrant readyRead from dispatching a single frame twice.
        self._executing: set[QLocalSocket] = set()
        self._workspace_key = socket_name(self.workspace)
        if not self.server.listen(self._workspace_key):
            self.lock.unlock()
            raise WorkbenchError("PIPE_UNAVAILABLE", "本地控制连接不可用。请检查是否已打开另一个工作台。")

    def _connect(self):
        while self.server.hasPendingConnections():
            connection = self.server.nextPendingConnection()
            self.buffers[connection] = bytearray()
            connection.readyRead.connect(lambda socket=connection: self._read(socket))
            connection.disconnected.connect(lambda socket=connection: self._disconnect(socket))
            if connection.bytesAvailable():
                self._read(connection)

    def _observe_session(self, last: str) -> None:
        if self.server.isListening():
            active = any(bool(data) for data in self.buffers.values())
            self.session_changed.emit("REQUEST_ACTIVE" if active else last)

    def _disconnect(self, socket: QLocalSocket) -> None:
        data = self.buffers.pop(socket, None)
        # No received bytes means a readiness connection, not a lost request.
        if data:
            self._observe_session("REQUEST_INTERRUPTED")
        socket.deleteLater()

    def _read(self, socket: QLocalSocket) -> None:
        if socket not in self.buffers or socket in self._executing:
            return
        self._executing.add(socket)
        try:
            self._read_once(socket)
        finally:
            self._executing.discard(socket)

    def _read_once(self, socket: QLocalSocket) -> None:
        data = self.buffers.get(socket)
        if data is None:
            return
        try:
            data.extend(bytes(socket.readAll()))
        except (RuntimeError, OSError):
            self.buffers.pop(socket, None)
            self._observe_session("REQUEST_INTERRUPTED")
            return
        if not data:
            return
        self._observe_session("REQUEST_ACTIVE")
        if socket not in self.buffers or not self.server.isListening():
            return
        if len(data) > _FRAME_LIMIT:
            response = error_reply("INVALID_ARGUMENT", "请求超过本地连接允许的大小。")
        elif not data.endswith(b"\n"):
            return
        else:
            response = self._execute(data)
        identity = _trial_identity(response, self._workspace_key)

        def withdraw_trial():
            result = response.get("result") if type(response) is dict else None
            trace = getattr(self.commands, "trace_session", None)
            if trace is not None and type(result) is dict and type(result.get("trace_proposal_id")) is str:
                trace.withdraw_external(result["trace_proposal_id"])
            if type(result) is dict and type(result.get("path_edit_preview_id")) is str:
                self.commands._drop_path_edit(result["path_edit_preview_id"])
            if type(result) is dict and type(result.get("tree_preview_id")) is str:
                self.commands._drop_tree(result["tree_preview_id"])
            if type(result) is dict and type(result.get("fixture_preview_id")) is str:
                self.commands._drop_fixture(result["fixture_preview_id"])
            if type(result) is dict and type(result.get("catalog_preview_id")) is str:
                self.commands._drop_catalog(result["catalog_preview_id"])
            if type(result) is dict and type(result.get("jdp_bundle_preview_id")) is str:
                self.commands._drop_jdp_bundle(result["jdp_bundle_preview_id"])
            if type(result) is dict and type(result.get("opened_sculpt_scope_id")) is str:
                self.commands._clear_sculpt_scope(result["opened_sculpt_scope_id"])
            if type(result) is dict and type(result.get("sculpt_preview_id")) is str:
                self.commands._drop_sculpt(result["sculpt_preview_id"])
            if type(result) is dict and type(result.get("scan_preview_id")) is str:
                self.commands._drop_scan(result["scan_preview_id"])
            if type(result) is dict and type(result.get("surface_preview_id")) is str:
                self.commands._drop_surface(result["surface_preview_id"])
            if type(result) is dict and type(result.get("spatial_curve_preview_id")) is str:
                self.commands._drop_spatial_curve(result["spatial_curve_preview_id"])
            if type(result) is dict and type(result.get("art_surface_preview_id")) is str:
                self.commands._drop_art_surface(result["art_surface_preview_id"])
            if type(result) is dict and type(result.get("section_relief_preview_id")) is str:
                self.commands._drop_section_relief(result["section_relief_preview_id"])
            if type(result) is dict and type(result.get("image_height_preview_id")) is str:
                self.commands._drop_image_height(result["image_height_preview_id"])
            if type(result) is dict and type(result.get("sheet_preview_id")) is str:
                self.commands._drop_sheet_preview(result["sheet_preview_id"])
            if type(result) is dict and type(result.get("industry_preview_id")) is str:
                self.commands._drop_industry_circles(result["industry_preview_id"])
            if type(result) is dict and type(result.get("artwork_preview_id")) is str:
                self.commands._drop_artwork_library(result["artwork_preview_id"])
            if type(result) is dict and type(result.get("dimension_preview_id")) is str:
                self.commands._drop_design_dimension(result["dimension_preview_id"])
            if type(result) is dict and type(result.get("design_paint_preview_id")) is str:
                self.commands._drop_design_paint(result["design_paint_preview_id"])
            if type(result) is dict and type(result.get("node_preview_id")) is str:
                self.commands._drop_node_edit(result["node_preview_id"])
            if type(result) is dict and type(result.get("path_text_preview_id")) is str:
                self.commands._drop_path_text(result["path_text_preview_id"])
            if type(result) is dict and type(result.get("text_preview_id")) is str:
                self.commands._drop_editable_text(result["text_preview_id"])
            if type(result) is dict and type(result.get("repair_preview_id")) is str:
                self.commands._drop_design_repair(result["repair_preview_id"])
            if identity is not None:
                self.commands._cancel_managed_edit_handoff(
                    self.workspace, preview_id=identity[0], plan_hash=identity[1])

        # A close/reentrant disconnect while calculating cannot leave an unseen
        # trial available. A normal disconnect AFTER a response is not session loss.
        if socket not in self.buffers or not self.server.isListening():
            withdraw_trial()
            self._observe_session("REQUEST_INTERRUPTED")
            return
        self.buffers.pop(socket, None)
        original_managed = (type(response) is dict and type(response.get("result")) is dict
                            and response["result"].get("local_confirmation_required") is True)
        if not _response_envelope(response) or (original_managed and identity is None):
            withdraw_trial()
            response = error_reply("INVALID_RESPONSE", "本地命令回应不符合协议。")
        try:
            raw = _encode(response)
        except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
            withdraw_trial()
            log.warning("Local response could not be encoded")
            response = error_reply("INVALID_RESPONSE", "本地命令回应无法编码，请重新核对状态。")
            raw = _encode(response)
        if len(raw) > _FRAME_LIMIT:
            withdraw_trial()
            response = error_reply("RESULT_TOO_LARGE", "返回内容过大，请缩小查询范围。")
            raw = _encode(response)
        try:
            written = socket.write(raw)
            if written != len(raw):
                withdraw_trial()
            socket.disconnectFromServer()
        except (RuntimeError, OSError):
            # The socket may have disappeared during response delivery. Never
            # assume a live edit failed or cancel another request's ticket.
            withdraw_trial()
            written = -1
            log.warning("Local response could not be queued")
        if self.server.isListening():
            code = "OK" if response["ok"] else safe_activity(response["error"]["code"])
            self.activity_changed.emit(code if written == len(raw) else "RESPONSE_UNSENT")
            self._observe_session("REQUEST_FINISHED" if written == len(raw) else "REQUEST_INTERRUPTED")

    def _execute(self, data: bytearray) -> dict:
        try:
            request = json.loads(data)
            if (type(request) is not dict
                    or request.keys() not in ({"tool", "arguments"}, {"tool", "arguments", "installed_build"})
                    or type(request["tool"]) is not str or type(request["arguments"]) is not dict):
                raise ValueError("invalid request shape")
            local_build = getattr(self, "_installed_build", None)
            supplied = request.get("installed_build")
            if ("installed_build" in request and (type(supplied) is not str or fullmatch(r"[0-9a-f]{64}", supplied) is None)
                    or supplied != local_build):
                return error_reply("BUILD_MISMATCH", "请使用同一已安装版本的桌面和 MCP 入口。")
            result = self.commands.call_local(request["tool"], request["arguments"], self.workspace)
            return {"ok": True, "result": result}
        except WorkbenchError as error:
            # Deliberate domain errors are returned to the requesting same-user
            # client, never copied to transport diagnostics or logs.
            return error_reply(error.code, str(error))
        except (ValueError, UnicodeError, RecursionError):
            return error_reply("INVALID_ARGUMENT", "本地请求格式无效，请核对工具参数。")
        except Exception:
            # Exception text and tracebacks may contain caller values or private paths.
            log.error("Unhandled local workbench command")
            return error_reply("INTERNAL_ERROR", "桌面命令执行失败，请重新读取当前工程状态。")

    def close(self) -> None:
        self.server.close()
        # Actual listener shutdown, not each request socket's normal disconnect.
        trace = getattr(self.commands, "trace_session", None)
        if trace is not None:
            trace.withdraw_external()
        self.commands._drop_sheet_preview()
        self.commands._drop_art_surface()
        self.commands._drop_surface()
        self.commands._drop_scan()
        self.commands._catalog_ticket = None
        self.commands._tree_ticket = None
        self.commands._fixture_ticket = None
        self.commands._drop_jdp_bundle()
        if self.commands._sculpt_scope is not None:
            self.commands._clear_sculpt_scope(self.commands._sculpt_scope.key)
        self.commands._drop_sculpt()
        self.commands._drop_spatial_curve()
        self.commands._drop_section_relief()
        self.commands._drop_image_height()
        self.commands._industry_ticket = None
        self.commands._artwork_ticket = None
        self.commands._dimension_ticket = None
        self.commands._paint_ticket = None
        self.commands._path_text_ticket = None
        self.commands._text_ticket = None
        self.commands._repair_proposal = None
        self.commands._node_ticket = None  # node proposals never survive closing the local listener
        self.commands._cancel_managed_edit_handoff(self.workspace)
        self.listening_changed.emit(False)
        self.activity_changed.emit("")
        self.session_changed.emit("LISTENER_STOPPED")
        for socket in tuple(self.buffers):
            socket.abort()
        self.lock.unlock()


def request_tool(workspace: Path, name: str, arguments: dict) -> dict:
    socket = QLocalSocket()
    try:
        socket.connectToServer(socket_name(workspace))
        if not socket.waitForConnected(1200):
            return error_reply("APP_OFFLINE", f"请先打开同一项目的 {PRODUCT_NAME}。")
        try:
            build = installed_build()
        except WorkbenchError as error:
            return error_reply(error.code, str(error))
        request = {"tool": name, "arguments": arguments}
        if build is not None:
            request["installed_build"] = build
        frame = _encode(request)
        if len(frame) > _FRAME_LIMIT:
            return error_reply("INVALID_ARGUMENT", "请求超过本地连接允许的大小。")
        if socket.write(frame) != len(frame):
            return error_reply("APP_OFFLINE", "未完整送出指令，请先核对当前工程状态。")
        deadline = time.monotonic() + _READER_TIMEOUT_MS / 1000

        def remaining() -> int:
            return max(0, int((deadline - time.monotonic()) * 1000))

        while socket.bytesToWrite() > 0:
            if not socket.waitForBytesWritten(remaining()) and socket.bytesToWrite() > 0:
                if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                    return error_reply("CONNECTION_LOST", "连接已中断，请先检查当前工程状态。")
                return error_reply("APP_TIMEOUT", "发送超时，请先检查当前工程状态。")
        while not socket.canReadLine():
            if socket.bytesAvailable() > _FRAME_LIMIT:
                return error_reply("RESULT_TOO_LARGE", "返回内容过大。")
            if not socket.waitForReadyRead(remaining()) and not socket.canReadLine():
                if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                    return error_reply("CONNECTION_LOST", "连接已中断，未取得完整回应，请先检查当前工程状态。")
                return error_reply("APP_TIMEOUT", "等待桌面结果超时，请先检查当前工程状态。")
        raw = bytes(socket.readLine(_FRAME_LIMIT + 1))
        if len(raw) > _FRAME_LIMIT:
            return error_reply("RESULT_TOO_LARGE", "返回内容过大。")
        if not raw.endswith(b"\n"):
            return error_reply("INVALID_RESPONSE", "未取得完整本地回应，请先检查当前工程状态。")
        try:
            response = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return error_reply("INVALID_RESPONSE", "本地回应格式无效，请先检查当前工程状态。")
        if not _response_envelope(response):
            return error_reply("INVALID_RESPONSE", "本地回应不符合协议，请先检查当前工程状态。")
        return response
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        return error_reply("INVALID_ARGUMENT", "无法编码参数或读取桌面响应。")
    except (RuntimeError, OSError):
        return error_reply("APP_OFFLINE", "本地连接不可用，请先检查当前工程状态。")
    finally:
        try:
            socket.abort()
        except RuntimeError:
            pass
