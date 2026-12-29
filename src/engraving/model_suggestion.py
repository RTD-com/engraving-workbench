"""Optional, one-consent model text suggestion. Never an editor or registered tool."""

from dataclasses import dataclass, field
from hashlib import sha256
import http.client
import ipaddress
import json
import re
import socket
import ssl
from threading import Event, Lock, Thread
from time import monotonic
from types import MappingProxyType
from typing import Callable
from urllib.parse import urlsplit
from uuid import uuid4

from . import chinese_edit_task
from .cam import canonical_digest
from .document import WorkbenchError

PROTOCOL = "chat-completions"
CLAUDE_PROTOCOL = "claude-messages"
CLAUDE_ENDPOINT = "https://api.anthropic.com/v1/messages"
CLAUDE_VERSION = "2026-10-21"
PROMPT_BYTES = 4096
REPLY_BYTES = 32 * 1024
REVIEW_SECONDS = 180
REQUEST_SECONDS = 15
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}")
TOKEN = re.compile(r"[A-Za-z0-9._~+/-]{8,512}={0,2}")
ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
PATH = re.compile(r"(?:/[A-Za-z0-9_-]+){0,6}/chat/completions")
REFERENCE = re.compile(r"「([^「」\r\n]+)」")
NOTICE = (
    "只把已明确提供的编辑意图改写成一条固定语法的中文建议。返回一个 JSON 对象，唯一字段 task；"
    "不能确定时置 task 为 null。不要返回解释、Markdown、代码、工具调用或确认。"
    "目标仅限原文用「」明确写出的完整对象 ID 或确切图层名，不能推测选区、附近对象、图层或数值。"
    "句式为：把对象「完整ID」平移 X位移毫米，Y位移毫米；或把图层「确切图层名」的类型平移 X位移毫米，Y位移毫米。"
    "明确目标后也只可以用“的轮廓角色设为沿线/区域/外框/忽略”中的一个，或“的轮廓角色清除”。"
    "类型限直线、圆、圆弧、多段线、贝塞尔曲线。确知不动的一轴写 0；所有位移两轴明确写毫米，"
    "不可用科学计数法。每步是完整单句，用中文分号分隔，最多十二步。不要处理文件、刀路或设备。"
)
ERRORS = {
    "MODEL_PROTOCOL_INVALID": "请明确选择受支持的模型协议。",
    "MODEL_ENDPOINT_INVALID": "请填写与所选协议相符的 HTTPS 地址（443），不接受账号、IP、查询、片段或自定义端口。",
    "MODEL_NAME_INVALID": "请明确填写受支持样式的模型名。",
    "MODEL_PROMPT_INVALID": "请填写有限的手工文字，不要粘贴凭据或控制字符。",
    "MODEL_TICKET_UNAVAILABLE": "本次发送许可已取消、使用、替换或过期；请重新检查实际外发内容。",
    "MODEL_CONTEXT_STALE": "工程或选区已改变；本次许可与建议都不能再使用。",
    "MODEL_SEND_NOT_APPROVED": "未明确同意本次外发，没有发送请求。",
    "MODEL_TRANSPORT_DISABLED": "尚未由本地界面明确启用建议传输，没有发送请求。",
    "MODEL_TOKEN_INVALID": "需要本次明确输入的有效认证凭据，没有发送请求。",
    "MODEL_BUSY": "上一请求尚未退出，不会并行发送、重试或复用本次许可。",
    "MODEL_PENDING": "本次建议仍在处理。",
    "MODEL_TIMEOUT": "本次请求已超过期限，迟到的回复不会进入工作台。",
    "MODEL_NETWORK_FAILURE": "本次连接失败，未启用重试；请检查所选服务。",
    "MODEL_TLS_FAILURE": "服务的 HTTPS 验证未通过。",
    "MODEL_UNSAFE_ADDRESS": "服务解析结果不是可连接的公共地址，没有发送请求。",
    "MODEL_AUTH_REFUSED": "所选服务不接受本次认证或权限，请核对该服务与凭据。",
    "MODEL_RATE_LIMITED": "所选服务暂时限制请求次数或额度，本次不会自动重试。",
    "MODEL_STATUS_REFUSED": "服务未返回成功回复；不会跟随重定向或展示服务的错误正文。",
    "MODEL_REPLY_INVALID": "服务未返回受支持的单条完整 S30 文本建议。",
    "MODEL_NO_SUGGESTION": "这次没有可明确给出的中文任务建议；没有创建或提交编辑。",
    "MODEL_TARGET_UNGROUNDED": "建议目标未在本次手工文字中以「」明确给出，不能交给中文任务。",
}


def error(code):
    return WorkbenchError(code, ERRORS[code])


class _Stopped(Exception):
    """A fixed local status; transport/response details never become UI exceptions."""

    def __init__(self, code):
        self.code = code


def _require(condition, code):
    if not condition:
        raise _Stopped(code)


@dataclass(frozen=True, slots=True)
class Endpoint:
    url: str
    host: str
    path: str


def endpoint(value, protocol=PROTOCOL):
    adapter = _adapter(protocol)
    def fail():
        raise error("MODEL_ENDPOINT_INVALID")
    if (type(value) is not str or not 1 <= len(value) <= 512 or not value.isascii()
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
            or not value.startswith("https://") or any(char in value for char in "\\?#%")):
        fail()
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        fail()
    labels = host.split(".")
    if (parts.scheme != "https" or not 2 <= len(labels) or len(host) > 253
            or not all(LABEL.fullmatch(item) for item in labels) or not labels[-1][0].isalpha()
            or parts.username is not None or parts.password is not None or port not in (None, 443)
            or parts.netloc.lower() not in (host, host+":443")
            or labels[-1] in {"local", "localhost", "internal", "onion", "home", "lan", "test"}
            or (adapter.fixed_origin != (host, parts.path) if adapter.fixed_origin is not None
                else not PATH.fullmatch(parts.path))):
        fail()
    return Endpoint(f"https://{host}{parts.path}", host, parts.path)


def _checked_model(name):
    if type(name) is not str or not MODEL.fullmatch(name):
        raise error("MODEL_NAME_INVALID")
    return name


@dataclass(frozen=True, slots=True, repr=False)
class SessionRoute:
    """Explicitly remembered, local to one running window; never a send permission."""

    protocol: str
    destination: str
    model: str

    @classmethod
    def from_fields(cls, protocol, destination, model):
        # Use the *same* validation and canonical endpoint as an actual review.
        target = endpoint(destination, protocol)
        return cls(protocol, target.url, _checked_model(model))


@dataclass(frozen=True, slots=True)
class Outbound:
    endpoint: Endpoint
    body: bytes = field(repr=False)
    protocol: str = PROTOCOL

    headers: tuple[tuple[str, str], ...] = ()

    def contains_token(self, token):
        return (token.encode("ascii") in self.body or token in self.endpoint.url
                or any(token in name or token in value for name, value in self.headers))


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    content_type: str
    body: bytes = field(repr=False)
    content_encoding: str = "identity"


def _chat_body(prompt, model):
    return {"model": model, "messages": [{"role": "system", "content": NOTICE},
            {"role": "user", "content": prompt}], "stream": False, "n": 1, "store": False,
            "max_completion_tokens": 512, "response_format": {"type": "json_object"}}


def _claude_body(prompt, model):
    return {"model": model, "max_tokens": 512, "stream": False, "system": NOTICE,
            "messages": [{"role": "user", "content": prompt}]}


def _outbound(prompt, destination, model, protocol=PROTOCOL):
    target = endpoint(destination, protocol)
    model = _checked_model(model)
    if (type(prompt) is not str or not prompt.strip() or len(prompt) > PROMPT_BYTES
            or any(not c.isprintable() and c not in ("\r", "\n", "\t") for c in prompt)):
        raise error("MODEL_PROMPT_INVALID")
    try:
        if len(prompt.encode("utf-8")) > PROMPT_BYTES:
            raise error("MODEL_PROMPT_INVALID")
    except UnicodeError:
        raise error("MODEL_PROMPT_INVALID") from None
    adapter = _PROTOCOLS[protocol]
    body = json.dumps(adapter.body(prompt, model), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return Outbound(target, body, protocol, adapter.headers)


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate")
    return value


def _nonfinite(_):
    raise ValueError("nonfinite")


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_nonfinite)


def _content_type(value):
    if type(value) is not str or len(value) > 128:
        return False
    fields = [piece.strip().lower() for piece in value.split(";")]
    return fields in (["application/json"], ["application/json", "charset=utf-8"],
                      ["application/json", 'charset="utf-8"'])


def _check_status(status):
    if status in (401, 403):
        raise _Stopped("MODEL_AUTH_REFUSED")
    if status == 429:
        raise _Stopped("MODEL_RATE_LIMITED")
    _require(status == 200, "MODEL_STATUS_REFUSED")


def _chat_text(data):
    _require(type(data) is dict and set(data) <= {"id", "object", "created", "model", "choices", "usage",
             "system_fingerprint", "service_tier"} and data.get("object") == "chat.completion", "MODEL_REPLY_INVALID")
    choices = data.get("choices")
    _require(type(choices) is list and len(choices) == 1, "MODEL_REPLY_INVALID")
    choice = choices[0]
    _require(type(choice) is dict and set(choice) <= {"index", "finish_reason", "message", "logprobs"}
             and type(choice.get("index")) is int and choice["index"] == 0 and choice.get("finish_reason") == "stop"
             and choice.get("logprobs") is None, "MODEL_REPLY_INVALID")
    message = choice.get("message")
    _require(type(message) is dict and set(message) <= {"role", "content", "refusal", "annotations", "tool_calls",
             "function_call"} and message.get("role") == "assistant" and type(message.get("content")) is str
             and all(message.get(key) is None for key in ("refusal", "tool_calls", "function_call"))
             and message.get("annotations") in (None, []), "MODEL_REPLY_INVALID")
    return message["content"]


def _zero_counters(value, names):
    return value is None or (type(value) is dict and set(value) <= names
                             and all(type(count) is int and count == 0 for count in value.values()))


def _claude_text(data):
    _require(type(data) is dict and set(data) <= {"id", "type", "role", "content", "model", "container", "usage",
             "diagnostics", "stop_details", "stop_reason", "stop_sequence"}
             and data.get("type") == "message" and data.get("role") == "assistant"
             and data.get("stop_reason") == "end_turn"
             and all(data.get(key) is None for key in ("container", "diagnostics", "stop_details", "stop_sequence")),
             "MODEL_REPLY_INVALID")
    usage = data.get("usage")
    _require(usage is None or (type(usage) is dict
             and set(usage) <= {"cache_creation", "cache_creation_input_tokens", "cache_read_input_tokens",
                                "inference_geo", "input_tokens", "output_tokens", "output_tokens_details",
                                "server_tool_use", "service_tier", "speed"}
             and _zero_counters(usage.get("server_tool_use"), {"web_fetch_requests", "web_search_requests"})
             and _zero_counters(usage.get("output_tokens_details"), {"thinking_tokens"})), "MODEL_REPLY_INVALID")
    blocks = data.get("content")
    _require(type(blocks) is list and len(blocks) == 1, "MODEL_REPLY_INVALID")
    block = blocks[0]
    _require(type(block) is dict and set(block) <= {"type", "text", "citations"}
             and block.get("type") == "text" and type(block.get("text")) is str
             and block.get("citations") in (None, []), "MODEL_REPLY_INVALID")
    return block["text"]


@dataclass(frozen=True, slots=True)
class _Protocol:
    body: Callable[[str, str], dict]
    text: Callable[[object], str]
    headers: tuple[tuple[str, str], ...] = ()
    fixed_origin: tuple[str, str] | None = None


_PROTOCOLS = MappingProxyType({
    PROTOCOL: _Protocol(_chat_body, _chat_text),
    CLAUDE_PROTOCOL: _Protocol(_claude_body, _claude_text, (("anthropic-version", CLAUDE_VERSION),),
                               ("api.anthropic.com", "/v1/messages")),
})


def _adapter(protocol):
    if type(protocol) is not str or protocol not in _PROTOCOLS:
        raise error("MODEL_PROTOCOL_INVALID")
    return _PROTOCOLS[protocol]


def _suggestion(reply, allowed, token, protocol=PROTOCOL):
    try:
        _require(type(reply) is Reply and type(reply.status) is int, "MODEL_REPLY_INVALID")
        _check_status(reply.status)
        _require(_content_type(reply.content_type) and type(reply.content_encoding) is str
                 and reply.content_encoding.lower() in ("", "identity")
                 and type(reply.body) is bytes and 0 < len(reply.body) <= REPLY_BYTES, "MODEL_REPLY_INVALID")
        data = _json(reply.body.decode("utf-8"))
        offered = _json(_PROTOCOLS[protocol].text(data))
        _require(type(offered) is dict and set(offered) == {"task"}, "MODEL_REPLY_INVALID")
        task = offered["task"]
        _require(task is not None, "MODEL_NO_SUGGESTION")
        _require(type(task) is str and token not in task, "MODEL_REPLY_INVALID")
        clauses = chinese_edit_task.parse(task)
        _require(all(dict(clause.query_parts).get("entity_id", dict(clause.query_parts).get("layer")) in allowed
                     for clause in clauses), "MODEL_TARGET_UNGROUNDED")
        return task
    except (ValueError, RecursionError, WorkbenchError):
        raise _Stopped("MODEL_REPLY_INVALID") from None


class Budget:
    """Transport can register one socket, which is shut down on cancellation."""

    def __init__(self, deadline):
        self.deadline = deadline
        self._lock = Lock()
        self._socket = None
        self._code = None
        self.wakeup = Event()

    @property
    def code(self):
        with self._lock:
            return self._code

    def remaining(self):
        code = self.code
        if code is not None:
            raise _Stopped(code)
        seconds = self.deadline - monotonic()
        if seconds <= 0:
            raise _Stopped("MODEL_TIMEOUT")
        return seconds

    def attach(self, handle):
        with self._lock:
            code = self._code
            if code is None:
                self._socket = handle
        if code is not None:
            handle.close()
            raise _Stopped(code)

    def abort(self, code):
        with self._lock:
            if self._code is not None:
                return
            self._code = code
            handle, self._socket = self._socket, None
            self.wakeup.set()
        if handle is not None:
            try:
                handle.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:
                try:
                    handle.close()
                except OSError:
                    pass


def _one_public_address(host, budget):
    budget.remaining()
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    budget.remaining()  # System DNS may block; an expired worker may no longer connect.
    _require(1 <= len(records) <= 32, "MODEL_UNSAFE_ADDRESS")
    for family, kind, protocol, _, address in records:
        try:
            ip = ipaddress.ip_address(address[0])
            safe = (ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local)
                    and "%" not in address[0] and address[1] == 443)
        except (TypeError, ValueError, IndexError):
            safe = False
        _require(safe and family in (socket.AF_INET, socket.AF_INET6) and kind == socket.SOCK_STREAM
                 and protocol == socket.IPPROTO_TCP and (family != socket.AF_INET6 or address[3] == 0),
                 "MODEL_UNSAFE_ADDRESS")
    family, kind, protocol, _, address = records[0]  # One pinned address; no fallback/retry.
    return family, kind, protocol, address


class HTTPSChatTransport:
    """Direct, optional TLS transport. No client defaults, discovery, env proxies or redirects."""

    def __call__(self, request, headers, budget):
        connection, raw, encrypted = None, None, None
        try:
            host = request.endpoint.host
            family, kind, protocol, address = _one_public_address(host, budget)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_default_certs(ssl.Purpose.SERVER_AUTH)
            raw = socket.socket(family, kind, protocol)
            budget.attach(raw)
            raw.settimeout(budget.remaining())
            raw.connect(address)
            raw.settimeout(budget.remaining())
            encrypted = tls.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False)
            budget.attach(encrypted)
            encrypted.settimeout(budget.remaining())
            encrypted.do_handshake()
            encrypted.settimeout(budget.remaining())
            connection = http.client.HTTPConnection(host, 443)
            connection.sock = encrypted  # TLS pinned to the actual reviewed host/address; never call connect again.
            connection.auto_open = False
            connection.set_debuglevel(0)
            budget.remaining()
            connection.request("POST", request.endpoint.path, body=request.body, headers={
                **headers, "Content-Type": "application/json", "Accept": "application/json",
                "Accept-Encoding": "identity", "Connection": "close",
            })
            budget.remaining()
            with connection.getresponse() as response:
                _check_status(response.status)
                values = response.headers
                kind = values.get_all("Content-Type", [])
                encoding = values.get_all("Content-Encoding", [])
                lengths = values.get_all("Content-Length", [])
                transfer = values.get_all("Transfer-Encoding", [])
                _require(len(kind) == 1 and _content_type(kind[0]) and len(encoding) <= 1
                         and (not encoding or encoding[0].lower() == "identity")
                         and len(lengths) <= 1 and len(transfer) <= 1
                         and (not transfer or transfer[0].lower() == "chunked" and not lengths)
                         and (not lengths or re.fullmatch(r"[0-9]{1,9}", lengths[0])
                              and 0 < int(lengths[0]) <= REPLY_BYTES), "MODEL_REPLY_INVALID")
                raw_reply = bytearray()
                while True:
                    budget.remaining()
                    chunk = response.read1(min(4096, REPLY_BYTES + 1 - len(raw_reply)))
                    if not chunk:
                        break
                    raw_reply.extend(chunk)
                    _require(len(raw_reply) <= REPLY_BYTES, "MODEL_REPLY_INVALID")
                _require(not lengths or len(raw_reply) == int(lengths[0]), "MODEL_REPLY_INVALID")
                budget.remaining()
                return Reply(response.status, kind[0], bytes(raw_reply), encoding[0] if encoding else "identity")
        except ssl.SSLError:
            raise _Stopped("MODEL_TLS_FAILURE") from None
        except (TimeoutError, socket.timeout):
            raise _Stopped("MODEL_TIMEOUT") from None
        except (OSError, http.client.HTTPException, ValueError):
            raise _Stopped("MODEL_NETWORK_FAILURE") from None
        finally:
            if connection is not None:
                connection.close()
            for handle in (encrypted, raw):
                if handle is not None:
                    handle.close()


@dataclass(frozen=True, slots=True)
class DocumentStamp:
    context: chinese_edit_task.Context
    document_id: str

    def matches(self, doc):
        return self.document_id == doc.id and self.context.matches(doc)

    def report(self):
        return {"document_id": self.document_id, "revision": self.context.revision,
                "selection_epoch": self.context.selection_epoch}


@dataclass(frozen=True, slots=True)
class Review:
    key: str
    digest: str
    stamp: DocumentStamp
    expires: float
    outbound: Outbound = field(repr=False)
    references: frozenset[str] = field(repr=False)

    def matches(self, key, digest):
        return self.key == key and self.digest == digest


class Exchange:
    """Pure, bounded worker object: has no Document, Commands, or edit authority."""

    def __init__(self, outbound, references, transport, token, deadline):
        self._outbound, self._references = outbound, references
        self._transport, self._secret = transport, token
        self._budget = Budget(deadline)
        self._lock = Lock()
        self._started = False
        self._done = Event()
        self._result = None

    def abort(self, code):
        with self._lock:
            self._secret = None
            if not self._started:
                self._done.set()
        self._budget.abort(code)

    @property
    def done(self):
        return self._done.is_set()

    @property
    def code(self):
        return self._budget.code

    def _work(self, token):
        try:
            self._budget.remaining()
            headers = dict(self._outbound.headers) | {"Authorization": "Bearer " + token}
            response = self._transport(self._outbound, headers, self._budget)
            self._budget.remaining()
            answer = (_suggestion(response, self._references, token, self._outbound.protocol), None)
        except _Stopped as refused:
            code = refused.code
            answer = (None, code if type(code) is str and code in ERRORS else "MODEL_NETWORK_FAILURE")
        except Exception:
            answer = (None, "MODEL_NETWORK_FAILURE")
        finally:
            # No traceback or transport failure details cross to the editing UI.
            self._result = answer if "answer" in locals() else (None, "MODEL_NETWORK_FAILURE")
            self._done.set()
            self._budget.wakeup.set()

    def run(self):
        """Call on a worker if integrated into a GUI. This never reads or changes Commands."""
        with self._lock:
            if self._started:
                raise error("MODEL_TICKET_UNAVAILABLE")
            if self._secret is None:
                return
            secret, self._secret = self._secret, None
            self._started = True
            try:
                Thread(target=self._work, args=(secret,), daemon=True, name="model-suggestion").start()
            except RuntimeError:
                self._result = (None, "MODEL_NETWORK_FAILURE")
                self._done.set()
                self._budget.wakeup.set()
                return
        del secret
        try:
            if not self._budget.wakeup.wait(self._budget.remaining()):
                self.abort("MODEL_TIMEOUT")
        except _Stopped as stopped:
            self.abort(stopped.code)

    def outcome(self):
        code = self.code
        if code:
            raise error(code)
        if not self._done.is_set():
            if self._budget.deadline <= monotonic():
                self.abort("MODEL_TIMEOUT")
                raise error("MODEL_TIMEOUT")
            raise error("MODEL_PENDING")
        if self._budget.deadline <= monotonic():
            raise error("MODEL_TIMEOUT")
        task, code = self._result
        if code:
            raise error(code)
        return task


class Workflow:
    def __init__(self, transport=None):
        self._transport = transport
        self._lock = Lock()
        self._review = self._active = self._occupied = None

    def _stop(self, code):
        self._review = None
        if self._active is not None:
            _, exchange = self._active
            exchange.abort(code)
            self._active = None
        if self._occupied is not None and self._occupied.done:
            self._occupied = None

    def invalidate(self, doc):
        with self._lock:
            review = self._review or (self._active[0] if self._active else None)
            if review is not None and not review.stamp.matches(doc):
                self._stop("MODEL_CONTEXT_STALE")

    def prepare(self, doc, prompt, destination, model, protocol=PROTOCOL):
        with self._lock:
            self._stop("MODEL_TICKET_UNAVAILABLE")
            stamp = DocumentStamp(chinese_edit_task.Context.capture(doc), doc.id)
            outbound = _outbound(prompt, destination, model, protocol)
            payload = {
                "scope": "model_suggestion_transfer_review", "protocol": outbound.protocol, "schema_version": 1,
                "endpoint": outbound.endpoint.url, "model": model, "method": "POST",
                "headers": dict(outbound.headers),
                "body_utf8": outbound.body.decode("utf-8"), "body_sha256": sha256(outbound.body).hexdigest(),
                **stamp.report(), "requires_send_approval": True, "expires_in_seconds": REVIEW_SECONDS,
            }
            key, digest = uuid4().hex, canonical_digest(payload)
            references = frozenset(REFERENCE.findall(prompt))
            self._review = Review(key, digest, stamp, monotonic() + REVIEW_SECONDS, outbound, references)
            return payload | {"review_id": key, "review_hash": digest}

    def cancel(self, key, digest):
        with self._lock:
            if self._review is not None and self._review.matches(key, digest):
                self._review = None
                return True
            if self._active is not None and self._active[0].matches(key, digest):
                self._stop("MODEL_TICKET_UNAVAILABLE")
                return True
            return False

    def current(self, doc, key, digest):
        with self._lock:
            review = self._review
            if review is None or not review.matches(key, digest):
                return False
            if not review.stamp.matches(doc) or monotonic() >= review.expires:
                self._review = None
                return False
            return True

    def begin(self, doc, key, digest, token, authorized, guards):
        with self._lock:
            review = self._review
            if (type(key) is not str or type(digest) is not str or not ID.fullmatch(key) or not HASH.fullmatch(digest)
                    or review is None or not review.matches(key, digest)):
                raise error("MODEL_TICKET_UNAVAILABLE")
            self._review = None  # Every matching attempt consumes the one-time ticket.
            context = review.stamp.context
            if (not review.stamp.matches(doc) or tuple(map(type, guards)) != (str, int, int)
                    or guards != (review.stamp.document_id, context.revision, context.selection_epoch)):
                raise error("MODEL_CONTEXT_STALE")
            now = monotonic()
            if now >= review.expires:
                raise error("MODEL_TICKET_UNAVAILABLE")
            if authorized is not True:
                raise error("MODEL_SEND_NOT_APPROVED")
            if self._transport is None:
                raise error("MODEL_TRANSPORT_DISABLED")
            if type(token) is not str or not TOKEN.fullmatch(token) or review.outbound.contains_token(token):
                raise error("MODEL_TOKEN_INVALID")
            if self._occupied is not None and not self._occupied.done:
                raise error("MODEL_BUSY")
            exchange = Exchange(review.outbound, review.references, self._transport, token,
                                min(review.expires, now + REQUEST_SECONDS))
            self._active, self._occupied = (review, exchange), exchange
            return exchange

    def finish(self, doc, exchange):
        with self._lock:
            if self._active is None or self._active[1] is not exchange:
                code = exchange.code if type(exchange) is Exchange else None
                raise error(code or "MODEL_TICKET_UNAVAILABLE")
            review = self._active[0]
            if not review.stamp.matches(doc):
                self._stop("MODEL_CONTEXT_STALE")
                raise error("MODEL_CONTEXT_STALE")
            try:
                task = exchange.outcome()
            except WorkbenchError as refused:
                if refused.code != "MODEL_PENDING":
                    self._active = None
                raise
            finally:
                if self._occupied is exchange and exchange.done:
                    self._occupied = None
            self._active = None
            return {"scope": "model_suggestion", "schema_version": 1, "status": "suggested",
                    **review.stamp.report(), "review_id": review.key, "review_hash": review.digest,
                    "task": task, "requires_manual_s30_review": True}
