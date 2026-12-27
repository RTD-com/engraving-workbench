"""One request per connection on a workspace-scoped, same-user Qt socket."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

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


def error_reply(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"


class LocalCommandServer(QObject):
    listening_changed = Signal(bool)
    # A completed response, not a persistent session or authenticated client.
    activity_changed = Signal(str)

    def __init__(self, commands: Commands, workspace: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.commands = commands
        self.workspace = workspace.resolve()
        if not self.workspace.is_dir():
            raise WorkbenchError("INVALID_WORKSPACE", "找不到项目目录。")
        self.lock = QLockFile(str(self.workspace / ".engraving.lock"))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            if self.lock.error() == QLockFile.LockError.LockFailedError:
                raise WorkbenchError("APP_ALREADY_RUNNING", "这个项目已经打开了一个二维精雕工作台。")
            raise WorkbenchError("PIPE_UNAVAILABLE", "无法在项目目录建立本地连接锁。")
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connect)
        self.buffers: dict[QLocalSocket, bytearray] = {}
        if not self.server.listen(socket_name(self.workspace)):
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

    def _disconnect(self, socket: QLocalSocket) -> None:
        self.buffers.pop(socket, None)
        socket.deleteLater()

    def _read(self, socket: QLocalSocket) -> None:
        data = self.buffers.get(socket)
        if data is None:
            return
        data.extend(bytes(socket.readAll()))
        if len(data) > _FRAME_LIMIT:
            response = error_reply("INVALID_ARGUMENT", "请求超过本地连接允许的大小。")
        elif not data.endswith(b"\n"):
            return
        else:
            response = self._execute(data)
        result = response.get("result")
        managed = isinstance(result, dict) and result.get("local_confirmation_required") is True

        def withdraw_trial():
            if managed:
                self.commands._cancel_managed_edit_handoff(
                    self.workspace, preview_id=result["preview_id"], plan_hash=result["plan_hash"])

        # A close/reentrant disconnect while calculating cannot leave an unseen
        # trial available. A normal disconnect AFTER a response is not session loss.
        if socket not in self.buffers or not self.server.isListening():
            withdraw_trial()
            return
        self.buffers.pop(socket, None)
        raw = _encode(response)
        if len(raw) > _FRAME_LIMIT:
            withdraw_trial()
            response = error_reply("RESULT_TOO_LARGE", "返回内容过大，请缩小查询范围。")
            raw = _encode(response)
        written = socket.write(raw)
        if written != len(raw):
            withdraw_trial()
        socket.disconnectFromServer()
        # Report only an actual handled request/result code, not its arguments or body.
        if self.server.isListening():
            code = "OK" if response["ok"] else response["error"]["code"]
            self.activity_changed.emit(code if written == len(raw) else "RESPONSE_UNSENT")

    def _execute(self, data: bytearray) -> dict:
        try:
            request = json.loads(data)
            if not isinstance(request, dict) or not isinstance(request.get("tool"), str) or not isinstance(
                request.get("arguments"), dict
            ):
                raise ValueError("请求需要工具名称和参数对象。")
            result = self.commands.call_local(request["tool"], request["arguments"], self.workspace)
            return {"ok": True, "result": result}
        except WorkbenchError as error:
            return error_reply(error.code, str(error))
        except (ValueError, UnicodeError) as error:
            return error_reply("INVALID_ARGUMENT", str(error))
        except Exception:
            log.exception("Unhandled local workbench command")
            return error_reply("INTERNAL_ERROR", "桌面命令执行失败，请重新读取当前工程状态。")

    def close(self) -> None:
        self.server.close()
        # Actual listener shutdown, not each request socket's normal disconnect.
        self.commands._cancel_managed_edit_handoff(self.workspace)
        self.listening_changed.emit(False)
        self.activity_changed.emit("")
        for socket in tuple(self.buffers):
            socket.abort()
        self.lock.unlock()


def request_tool(workspace: Path, name: str, arguments: dict) -> dict:
    socket = QLocalSocket()
    socket.connectToServer(socket_name(workspace))
    if not socket.waitForConnected(1200):
        return error_reply("APP_OFFLINE", "请先打开同一项目的二维精雕工作台。")
    try:
        frame = _encode({"tool": name, "arguments": arguments})
        if len(frame) > _FRAME_LIMIT:
            return error_reply("INVALID_ARGUMENT", "请求超过本地连接允许的大小。")
        if socket.write(frame) == -1:
            return error_reply("APP_OFFLINE", "无法把指令送到桌面窗口。")
        deadline = time.monotonic() + _READER_TIMEOUT_MS / 1000

        def remaining() -> int:
            return max(0, int((deadline - time.monotonic()) * 1000))

        while socket.bytesToWrite() > 0:
            if not socket.waitForBytesWritten(remaining()) and socket.bytesToWrite() > 0:
                return error_reply("APP_TIMEOUT", "发送超时，请先检查当前工程状态。")
        while not socket.canReadLine():
            if socket.bytesAvailable() > _FRAME_LIMIT:
                return error_reply("RESULT_TOO_LARGE", "返回内容过大。")
            if not socket.waitForReadyRead(remaining()) and not socket.canReadLine():
                return error_reply("APP_TIMEOUT", "等待桌面结果超时，请先检查当前工程状态。")
        return json.loads(bytes(socket.readLine(_FRAME_LIMIT + 1)))
    except (ValueError, TypeError, UnicodeError, OverflowError):
        return error_reply("INVALID_ARGUMENT", "无法编码参数或读取桌面响应。")
    finally:
        socket.abort()

