"""A115 bounded connection diagnostics, not a client identity or permission."""
from pathlib import Path
from re import fullmatch

from .document import WorkbenchError
from .handoff_context import workspace_key


# The desktop diagnostic never displays arbitrary business codes or messages.
_ACTIVITY_CODES = frozenset({
    "", "OK", "INVALID_ARGUMENT", "UNKNOWN_TOOL", "WORKSPACE_MISMATCH", "STALE_DOCUMENT",
    "STALE_SELECTION", "APP_OFFLINE", "APP_TIMEOUT", "APP_ALREADY_RUNNING", "PIPE_UNAVAILABLE",
    "RESULT_TOO_LARGE", "RESPONSE_UNSENT", "CONNECTION_LOST", "INVALID_RESPONSE", "INTERNAL_ERROR", "INVALID_WORKSPACE",
    "LOCAL_CONFIRMATION_REQUIRED", "PATH_OUTSIDE_WORKSPACE", "COMMAND_REJECTED", "BUILD_MISMATCH",
})
_SESSION_TEXT = {
    "NO_REQUEST": "尚未观察本地请求会话",
    "REQUEST_ACTIVE": "实际本地请求会话处理中",
    "REQUEST_FINISHED": "实际本地请求已处理并排队回应，不代表已送达",
    "REQUEST_INTERRUPTED": "观察到本地请求中断或回应未送出",
    "LISTENER_STOPPED": "当前监听已停止或未启动",
}
_PROBE_ERRORS = {
    "APP_OFFLINE": "未取得工作台响应，请核对同一工作区是否已打开。",
    "APP_TIMEOUT": "未及时取得响应，请先核对当前状态，不自动重放。",
    "WORKSPACE_MISMATCH": "工作区不符，请核对本机窗口及 MCP 配置。",
    "BUILD_MISMATCH": "桌面与已安装 MCP 构建不一致，请通过同一安装的稳定入口重新连接。",
    "INVALID_WORKSPACE": "找不到或无法核对绑定工作区。",
    "INVALID_ARGUMENT": "连接检查参数无效。",
    "RESULT_TOO_LARGE": "连接检查回应超出允许范围。",
    "RESPONSE_UNSENT": "连接检查回应未送出，请重新核对连接。",
    "CONNECTION_LOST": "连接已中断，未取得完整回应，请先核对当前工程状态。",
    "INVALID_RESPONSE": "未取得符合协议的连接检查回应。",
    "INTERNAL_ERROR": "本地连接检查失败，请核对工作台。",
    "UNKNOWN_TOOL": "当前工作台不支持此连接检查，请核对软件版本。",
}


def safe_activity(code: object) -> str:
    return code if type(code) is str and code in _ACTIVITY_CODES else "COMMAND_REJECTED"


def session_text(state: object) -> str:
    return _SESSION_TEXT.get(state, _SESSION_TEXT["NO_REQUEST"]) if type(state) is str else _SESSION_TEXT["NO_REQUEST"]


def safe_session(state: object) -> str:
    return state if type(state) is str and state in _SESSION_TEXT else "NO_REQUEST"


def probe_context(workspace: Path, expected_workspace_key=None) -> dict:
    """A local Commands context is not itself evidence of a listening socket."""
    if expected_workspace_key is not None and (type(expected_workspace_key) is not str
            or not fullmatch(r"engraving-[a-f0-9]{24}", expected_workspace_key)):
        raise WorkbenchError("INVALID_ARGUMENT", "需要本机显示的工作区键或不指定。")
    try:
        root = workspace.resolve()
        if not root.is_dir():
            raise WorkbenchError("INVALID_WORKSPACE", _PROBE_ERRORS["INVALID_WORKSPACE"])
        key = workspace_key(root)
    except (OSError, RuntimeError, TypeError, AttributeError):
        raise WorkbenchError("INVALID_WORKSPACE", _PROBE_ERRORS["INVALID_WORKSPACE"]) from None
    if expected_workspace_key is not None and expected_workspace_key != key:
        raise WorkbenchError("WORKSPACE_MISMATCH", _PROBE_ERRORS["WORKSPACE_MISMATCH"])
    return context_report(key)


def context_report(key: str) -> dict:
    # Explicit allowlist: no document ID, path, selection, model or credentials.
    return {"scope": "bridge_status", "schema_version": 1, "workspace_key": key,
            "workbench_context": "available", "local_transport": "not_observed",
            "persistent_client": "unknown", "client_identity": "unverified",
            "authorization": "unchanged"}


def probe_error(code: object) -> dict:
    if type(code) is not str or code not in _PROBE_ERRORS:
        code = "INVALID_RESPONSE"
    return {"ok": False, "error": {"code": code, "message": _PROBE_ERRORS[code]}}


def verified_probe(response: object, key: str) -> dict:
    """Verify the bound reply from the real one-request transport, not a claim of ongoing connection."""
    if type(response) is not dict:
        return probe_error("INVALID_RESPONSE")
    if response.get("ok") is False:
        error = response.get("error")
        return probe_error(error.get("code") if type(error) is dict else None)
    if response.get("ok") is not True or type(result := response.get("result")) is not dict:
        return probe_error("INVALID_RESPONSE")
    if result.get("workspace_key") != key:
        return probe_error("WORKSPACE_MISMATCH")
    expected = context_report(key)
    if result != expected or type(result.get("schema_version")) is not int:
        return probe_error("INVALID_RESPONSE")
    return {"ok": True, "result": expected | {"local_transport": "response_received"}}
