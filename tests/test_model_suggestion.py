"""Model-suggestion consent/sandbox: entirely offline transport and TLS doubles."""

import asyncio
from email.message import Message
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch

from engraving import model_suggestion as suggestion
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_s30_chinese_edit_task import confirmed, moving


ENDPOINT = "https://assistant.vendor.example/v1/chat/completions"
MODEL = "local-fixture:small"
TOKEN = "fixture-auth-value-9876"
TARGET = "修边 中线"
PROMPT = f"只把图层「{TARGET}」的直线右移 1.25 毫米，Y 轴不移动。"
OFFER = f"把图层「{TARGET}」的直线平移 X1.25毫米，Y0毫米"


def completion(value, *, status=200, decision="stop", extra=None, content_type="application/json; charset=utf-8", n=1):
    message = {"role": "assistant", "content": json.dumps(value, ensure_ascii=False), **(extra or {})}
    reply = {"object": "chat.completion", "choices": [{"index": i, "finish_reason": decision, "message": message}
                                                     for i in range(n)]}
    return suggestion.Reply(status, content_type, json.dumps(reply, ensure_ascii=False).encode())


def approve(review, *, key=TOKEN, authorized=True):
    return {field: review[field] for field in ("review_id", "review_hash", "document_id")} | {
        "expected_revision": review["revision"], "expected_selection_epoch": review["selection_epoch"],
        "api_token": key, "authorized": authorized,
    }


class ModelSuggestionTests(unittest.TestCase):
    @staticmethod
    def at(c):
        return c.guard() | {"expected_selection_epoch": c.document.selection_epoch}

    def w(self, c, prompt=PROMPT, destination=ENDPOINT, model=MODEL):
        return c.prepare_model_suggestion(prompt, endpoint=destination, model=model, **self.at(c))

    def refuse(self, code, fn, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)

    @staticmethod
    def fixture(c):
        c.create_layer(TARGET, **c.guard())
        c.create_layer("只存在 CAD 的秘密-图层", **c.guard())
        a = c.create_line((436_001.625, -723_411.125), (436_009.875, -723_397.25), layer=TARGET, **c.guard())["entity_id"]
        b = c.create_circle((431_009.875, -723_497.25), 7.5, layer="只存在 CAD 的秘密-图层", **c.guard())["entity_id"]
        c.select_entities([b])
        return a, b

    @staticmethod
    def state(c):
        d = c.document
        return (d.drawing, d.revision, d.selection, d.selection_epoch, d._index, list(d._history),
                c._chinese_edit_tasks.resolution, c._chinese_edit_tasks.preview, c._edit_transaction_ticket)

    def test_precise_outbound_permissions_no_context_and_separate_real_s30_handoff(self):
        transport = Mock(return_value=completion({"task": OFFER}))
        c = Commands(model_suggestion_transport=transport)
        a, b = self.fixture(c)
        previous = c.resolve_chinese_edit_task(moving(b), **c.guard())
        old = c.preview_chinese_edit_task(previous["task"], previous["resolution_hash"], **self.at(c), choices=[])
        baseline = self.state(c)
        review = self.w(c)
        wire = review["body_utf8"].encode()
        self.assertEqual(review["endpoint"], ENDPOINT)
        self.assertEqual(sha256(wire).hexdigest(), review["body_sha256"])
        self.assertEqual(json.loads(wire), {
            "model": MODEL, "messages": [{"role": "system", "content": suggestion.NOTICE},
                                         {"role": "user", "content": PROMPT}],
            "n": 1, "stream": False, "store": False, "max_completion_tokens": 512, "response_format": {"type": "json_object"},
        })
        for private in (a, b, "436001", "723411", "只存在 CAD 的秘密", c.document.id,
                        old["task_preview_id"], old["task_hash"], review["review_id"], TOKEN):
            self.assertNotIn(private.encode(), wire)
        transport.assert_not_called()
        exchange = c.begin_model_suggestion(**approve(review))
        transport.assert_not_called()
        self.refuse("MODEL_PENDING", c.finish_model_suggestion, exchange)
        exchange.run()
        self.refuse("MODEL_TICKET_UNAVAILABLE", exchange.run)
        reply = c.finish_model_suggestion(exchange)
        request, headers, budget = transport.call_args.args
        self.assertEqual(request.body, wire)
        self.assertEqual(request.endpoint.url, ENDPOINT)
        self.assertEqual(headers, {"Authorization": "Bearer "+TOKEN})
        self.assertGreater(budget.deadline, 0)
        self.assertEqual((reply["task"], reply["status"], reply["requires_manual_s30_review"]), (OFFER, "suggested", True))
        self.assertEqual(self.state(c), baseline)
        self.assertTrue(c._chinese_edit_task_preview_is_current(old["task_preview_id"], old["task_hash"]))
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.finish_model_suggestion, exchange)
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(review))
        transport.assert_called_once()

        issued = c.resolve_chinese_edit_task(reply["task"], **c.guard())  # Explicit handoff, not part of suggestion flow.
        self.assertEqual([row["entity_id"] for row in issued["clauses"][0]["candidates"]], [a])
        edit = c.preview_chinese_edit_task(issued["task"], issued["resolution_hash"], **self.at(c), choices=[])
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [436_001.625, -723_411.125])
        c.confirm_chinese_edit_task(**confirmed(edit))
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [436_002.875, -723_411.125])
        self.assertEqual(c.document.selection, (b,))

    def test_default_and_wrong_approval_never_transmit_matching_failure_not_reusable(self):
        c = Commands()
        self.fixture(c)
        with patch.object(suggestion.socket, "getaddrinfo", side_effect=AssertionError("default is offline")) as dns:
            review = self.w(c)
            self.refuse("MODEL_TRANSPORT_DISABLED", c.send_model_suggestion, **approve(review))
            self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(review))
            dns.assert_not_called()
        invoked = Mock(return_value=completion({"task": OFFER}))
        c = Commands(model_suggestion_transport=invoked)
        self.fixture(c)
        for params, code in (({"authorized": False}, "MODEL_SEND_NOT_APPROVED"), ({"authorized": 1}, "MODEL_SEND_NOT_APPROVED"),
                             ({"api_token": "value\r\nnext-header"}, "MODEL_TOKEN_INVALID"),
                             ({"expected_revision": -1}, "MODEL_CONTEXT_STALE"),
                             ({"expected_selection_epoch": True}, "MODEL_CONTEXT_STALE")):
            reviewed = self.w(c)
            self.refuse(code, c.send_model_suggestion, **(approve(reviewed) | params))
            self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(reviewed))
        included_in_prompt = self.w(c, f"误贴认证值 {TOKEN}，不要外发。")
        self.refuse("MODEL_TOKEN_INVALID", c.send_model_suggestion, **approve(included_in_prompt))
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(included_in_prompt))
        invoked.assert_not_called()

    def test_exact_draft_replacement_endpoint_refusals_and_wrong_identity_does_not_cancel_new(self):
        transport = Mock(return_value=completion({"task": OFFER}))
        c = Commands(model_suggestion_transport=transport)
        self.fixture(c)
        old = self.w(c)
        new = self.w(c)
        self.assertEqual(old["review_hash"], new["review_hash"])
        self.assertNotEqual(old["review_id"], new["review_id"])
        self.assertFalse(c.cancel_model_suggestion(old["review_id"], old["review_hash"]))
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(old))
        self.assertTrue(c.model_suggestion_review_is_current(new["review_id"], new["review_hash"]))
        self.assertTrue(c.cancel_model_suggestion(new["review_id"], new["review_hash"]))
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(new))
        for bad in ("http://assistant.vendor.example/v1/chat/completions", "https://127.0.0.1/v1/chat/completions",
                    "https://name:token@assistant.vendor.example/v1/chat/completions",
                    ENDPOINT+"?code=example", ENDPOINT+"#", ENDPOINT.replace("/v1/", "/%2e%2e/"),
                    ENDPOINT.replace(".example/", ".example:444/"), "https://assistant.internal/v1/chat/completions",
                    ENDPOINT.replace("/v1/", "/../"), ENDPOINT.replace("assistant", "assis\t tant"),
                    "https://assistant.vendor.example/v1/other"):
            with self.subTest(destination=bad):
                review = self.w(c)
                self.refuse("MODEL_ENDPOINT_INVALID", self.w, c, destination=bad)
                self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(review))
        self.refuse("MODEL_NAME_INVALID", self.w, c, model="run <<external commands>>")
        self.refuse("MODEL_PROMPT_INVALID", self.w, c, prompt="\0violates")
        transport.assert_not_called()

    def test_responses_bounded_no_tools_no_free_code_no_implicit_targets_or_sensitive_errors(self):
        transport = Mock()
        c = Commands(model_suggestion_transport=transport)
        self.fixture(c)
        baseline = self.state(c)
        examples = [
            (completion({"task": None}), "MODEL_NO_SUGGESTION"),
            (completion({"task": OFFER}, decision="length"), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER}, n=2), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER}, extra={"tool_calls": [{"function": {"name": "edit"}}]}), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER}, extra={"refusal": "do not show provider text"}), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER}, status=302), "MODEL_STATUS_REFUSED"),
            (completion({"task": OFFER}, status=401), "MODEL_AUTH_REFUSED"),
            (completion({"task": OFFER}, status=403), "MODEL_AUTH_REFUSED"),
            (completion({"task": OFFER}, status=429), "MODEL_RATE_LIMITED"),
            (completion({"task": OFFER}, content_type="text/event-stream"), "MODEL_REPLY_INVALID"),
            (completion({"task": "先连接设备然后"+OFFER}), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER, "confirmed": True}), "MODEL_REPLY_INVALID"),
            (completion({"task": OFFER.replace(TARGET, "只存在 CAD 的秘密-图层")}), "MODEL_TARGET_UNGROUNDED"),
            (completion({"task": OFFER.replace(TARGET, TOKEN)}), "MODEL_REPLY_INVALID"),
            (suggestion.Reply(200, "application/json", b"{"*suggestion.REPLY_BYTES+b"more"), "MODEL_REPLY_INVALID"),
            (suggestion.Reply(200, "application/json", b'{"choices":[],"choices":[]}'), "MODEL_REPLY_INVALID"),
        ]
        for response, code in examples:
            with self.subTest(code=code):
                transport.return_value = response
                review = self.w(c)
                message = self.refuse(code, c.send_model_suggestion, **approve(review))
                self.assertNotIn(TOKEN, message)
                self.assertNotIn("provider text", message)
                self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(review))
        transport.side_effect = RuntimeError("sensitive provider body "+TOKEN)
        review = self.w(c)
        text = self.refuse("MODEL_NETWORK_FAILURE", c.send_model_suggestion, **approve(review))
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("provider", text)
        shadowed = self.w(c, "把选中的那条往右移，不知道对象名字")
        transport.side_effect = None
        transport.return_value = completion({"task": OFFER})
        self.refuse("MODEL_TARGET_UNGROUNDED", c.send_model_suggestion, **approve(shadowed))
        self.assertEqual(self.state(c), baseline)

    def test_before_dispatch_cancel_and_native_selection_aba_and_expiry(self):
        transport = Mock(return_value=completion({"task": OFFER}))
        c = Commands(model_suggestion_transport=transport)
        a, b = self.fixture(c)
        reviewed = self.w(c)
        exchange = c.begin_model_suggestion(**approve(reviewed))
        c.select_entities([a])
        c.select_entities([b])
        exchange.run()
        self.refuse("MODEL_CONTEXT_STALE", c.finish_model_suggestion, exchange)
        transport.assert_not_called()
        seen = self.w(c)
        x = c.begin_model_suggestion(**approve(seen))
        self.assertTrue(c.cancel_model_suggestion(seen["review_id"], seen["review_hash"]))
        x.run()
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.finish_model_suggestion, x)
        transport.assert_not_called()
        with patch.object(suggestion, "monotonic") as now:
            now.return_value = 40
            stale = self.w(c)
            now.return_value = 40 + suggestion.REVIEW_SECONDS
            self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(stale))
        transport.assert_not_called()

    def test_timeout_no_late_acceptance_or_parallel_transport_and_reentrant_edit(self):
        accepted, release = Event(), Event()
        def blocked(*_):
            accepted.set()
            if not release.wait(4):
                raise AssertionError("test failed to release worker")
            return completion({"task": OFFER})
        transport = Mock(side_effect=blocked)
        c = Commands(model_suggestion_transport=transport)
        a, b = self.fixture(c)
        baseline = self.state(c)
        with patch.object(suggestion, "REQUEST_SECONDS", 0.14):
            review = self.w(c)
            original = c.begin_model_suggestion(**approve(review))
            original.run()
        try:
            self.assertTrue(accepted.is_set())
            self.refuse("MODEL_TIMEOUT", c.finish_model_suggestion, original)
            next_one = self.w(c)
            self.refuse("MODEL_BUSY", c.send_model_suggestion, **approve(next_one))
            self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(next_one))
        finally:
            release.set()
        self.assertTrue(original._done.wait(2))
        self.refuse("MODEL_TIMEOUT", c.finish_model_suggestion, original)
        transport.assert_called_once()
        self.assertEqual(self.state(c), baseline)

        entered, lift = Event(), Event()
        def another(*_):
            entered.set()
            lift.wait(2)
            return completion({"task": OFFER})
        transport.side_effect = another
        review = self.w(c)
        active = c.begin_model_suggestion(**approve(review))
        runner = Thread(target=active.run)
        runner.start()
        try:
            self.assertTrue(entered.wait(2))
            c.select_entities([a])
            c.select_entities([b])
            runner.join(2)
            self.assertFalse(runner.is_alive())
            self.refuse("MODEL_CONTEXT_STALE", c.finish_model_suggestion, active)
        finally:
            lift.set()
            runner.join(2)
        self.assertTrue(active._done.wait(2))
        self.refuse("MODEL_CONTEXT_STALE", c.finish_model_suggestion, active)

    def test_real_mcp_list_and_dispatch_do_not_expose_model_credentials_or_send(self):
        c = Commands()
        with TemporaryDirectory() as tmp:
            tools = asyncio.run(make_server(Path(tmp)).list_tools())
            self.assertFalse(any("model_suggestion" in item.name for item in tools))
            self.refuse("UNKNOWN_TOOL", c.call_local, "send_model_suggestion", {"api_token": TOKEN}, Path(tmp))


class TransportBoundaryTests(unittest.TestCase):
    def test_https_direct_pins_socket_validates_hostname_and_never_follows_redirect(self):
        transfer = suggestion.HTTPSChatTransport()
        outbound = suggestion._outbound(PROMPT, ENDPOINT, MODEL)
        packed = completion({"task": OFFER}).body
        raw, wrapped, connection = Mock(), Mock(), Mock()
        context = Mock()
        context.wrap_socket.return_value = wrapped
        outgoing = Mock()
        outgoing.status, outgoing.headers = 200, Message()
        outgoing.headers.add_header("Content-Type", "application/json; charset=utf-8")
        outgoing.headers.add_header("Content-Length", str(len(packed)))
        outgoing.read1.side_effect = [packed, b""]
        connection.getresponse.return_value.__enter__ = Mock(return_value=outgoing)
        connection.getresponse.return_value.__exit__ = Mock(return_value=False)
        socket_mod = suggestion.socket
        addr = ("8.8.8.8", 443)
        record = (socket_mod.AF_INET, socket_mod.SOCK_STREAM, socket_mod.IPPROTO_TCP, "", addr)
        with (patch.object(socket_mod, "getaddrinfo", return_value=[record]) as resolver,
              patch.object(socket_mod, "socket", return_value=raw) as allocated,
              patch.object(suggestion.ssl, "SSLContext", return_value=context) as tls,
              patch.object(suggestion.http.client, "HTTPConnection", return_value=connection) as constructed):
            received = transfer(outbound, {"Authorization": "Bearer "+TOKEN}, suggestion.Budget(suggestion.monotonic()+2))
            self.assertEqual(received.body, packed)
            allocated.assert_called_once_with(socket_mod.AF_INET, socket_mod.SOCK_STREAM, socket_mod.IPPROTO_TCP)
            raw.connect.assert_called_once_with(addr)
            tls.assert_called_once_with(suggestion.ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs.assert_called_once_with(suggestion.ssl.Purpose.SERVER_AUTH)
            context.wrap_socket.assert_called_once_with(raw, server_hostname="assistant.vendor.example", do_handshake_on_connect=False)
            wrapped.do_handshake.assert_called_once()
            self.assertEqual(connection.request.call_args.args, ("POST", "/v1/chat/completions"))
            self.assertEqual(connection.request.call_args.kwargs["body"], outbound.body)
            self.assertEqual(connection.request.call_args.kwargs["headers"]["Authorization"], "Bearer "+TOKEN)
            self.assertFalse(connection.auto_open)
            connection.set_debuglevel.assert_called_once_with(0)

            outgoing.status = 302
            with self.assertRaises(suggestion._Stopped) as refusal:
                transfer(outbound, {"Authorization": "Bearer "+TOKEN}, suggestion.Budget(suggestion.monotonic()+2))
            self.assertEqual(refusal.exception.code, "MODEL_STATUS_REFUSED")
            self.assertEqual(constructed.call_count, 2)
            self.assertEqual(resolver.call_count, 2)
            self.assertEqual(connection.request.call_count, 2)

    def test_public_dns_refuses_private_mixed_or_late_response_before_socket(self):
        outbound = suggestion._outbound(PROMPT, ENDPOINT, MODEL)
        socket_mod = suggestion.socket
        proto = (socket_mod.AF_INET, socket_mod.SOCK_STREAM, socket_mod.IPPROTO_TCP, "")
        for bad in ("127.0.0.1", "192.168.2.42", "169.254.151.74", "224.0.0.1"):
            with self.subTest(ip=bad), patch.object(socket_mod, "getaddrinfo", return_value=[
                (*proto, ("8.8.8.8", 443)), (*proto, (bad, 443))]), patch.object(socket_mod, "socket") as allocate:
                with self.assertRaises(suggestion._Stopped) as refusal:
                    suggestion.HTTPSChatTransport()(outbound, {}, suggestion.Budget(suggestion.monotonic()+1))
                self.assertEqual(refusal.exception.code, "MODEL_UNSAFE_ADDRESS")
                allocate.assert_not_called()
        with patch.object(socket_mod, "getaddrinfo", return_value=[(*proto, ("8.8.8.8", 443))]),              patch.object(socket_mod, "socket") as allocate, patch.object(suggestion, "monotonic", side_effect=[0, 2]):
            with self.assertRaises(suggestion._Stopped) as refusal:
                suggestion.HTTPSChatTransport()(outbound, {}, suggestion.Budget(1))
            self.assertEqual(refusal.exception.code, "MODEL_TIMEOUT")
            allocate.assert_not_called()


# Independent synthetic response shaped like the public native Messages protocol.
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_PROTOCOL = "claude-messages"
CLAUDE_MODEL = "fixture-claude-plain-text"


def messages(value, *, status=200, envelope=None, block=None):
    content = {"type": "text", "text": json.dumps(value, ensure_ascii=False), "citations": None}
    content.update(block or {})
    data = {"id": "msg_fixture", "type": "message", "role": "assistant", "model": CLAUDE_MODEL,
            "content": [content], "container": None, "diagnostics": None,
            "stop_details": None, "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 17, "output_tokens": 12,
                      "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
                      "output_tokens_details": {"thinking_tokens": 0}}}
    data.update(envelope or {})
    return suggestion.Reply(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())


class ClaudeMessagesTests(unittest.TestCase):
    at = staticmethod(ModelSuggestionTests.at)
    fixture = staticmethod(ModelSuggestionTests.fixture)
    state = staticmethod(ModelSuggestionTests.state)
    refuse = ModelSuggestionTests.refuse

    def prepare(self, c, *, protocol=CLAUDE_PROTOCOL, destination=CLAUDE_URL, prompt=PROMPT):
        return c.prepare_model_suggestion(prompt, endpoint=destination, model=CLAUDE_MODEL, protocol=protocol, **self.at(c))

    def test_native_review_frozen_digest_auth_and_manual_s30(self):
        offline = Mock(return_value=messages({"task": OFFER}))
        c = Commands(model_suggestion_transport=offline)
        a, b = self.fixture(c)
        before = self.state(c)
        first = self.prepare(c)
        self.refuse("MODEL_SEND_NOT_APPROVED", c.send_model_suggestion, **approve(first, authorized=False))
        offline.assert_not_called()
        reviewed = self.prepare(c, destination="https://API.ANTHROPIC.COM:443/v1/messages")
        wire = reviewed["body_utf8"].encode("utf-8")
        self.assertEqual(reviewed["endpoint"], CLAUDE_URL)
        self.assertEqual(reviewed["protocol"], CLAUDE_PROTOCOL)
        self.assertEqual(reviewed["headers"], {"anthropic-version": "2026-10-21"})
        self.assertEqual(reviewed["body_sha256"], sha256(wire).hexdigest())
        self.assertEqual(json.loads(wire), {"model": CLAUDE_MODEL, "max_tokens": 512, "stream": False,
                                            "system": suggestion.NOTICE, "messages": [{"role": "user", "content": PROMPT}]})
        for forbidden in (TOKEN, "工程", a, b, c.document.id, reviewed["review_id"], "436001", "只存在 CAD 的秘密"):
            self.assertNotIn(forbidden.encode(), wire)
        tampered = {key: value for key, value in reviewed.items() if key not in ("review_hash", "review_id")}
        tampered["headers"] = {"anthropic-version": "2099-01-01"}
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion,
                    **(approve(reviewed) | {"review_hash": suggestion.canonical_digest(tampered)}))
        exchange = c.begin_model_suggestion(**approve(reviewed))
        offline.assert_not_called()
        reviewed["headers"]["anthropic-version"] = "2099-01-01"
        reviewed["body_utf8"] = "{}"
        exchange.run()
        task = c.finish_model_suggestion(exchange)["task"]
        request, headers, _ = offline.call_args.args
        self.assertEqual((request.endpoint.url, request.protocol, request.body), (CLAUDE_URL, CLAUDE_PROTOCOL, wire))
        self.assertEqual(headers, {"Authorization": "Bearer "+TOKEN, "anthropic-version": "2026-10-21"})
        self.assertEqual(self.state(c), before)
        self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(reviewed))
        offline.assert_called_once()
        resolution = c.resolve_chinese_edit_task(task, **c.guard())
        actual = c.preview_chinese_edit_task(task, resolution["resolution_hash"], choices=[], **self.at(c))
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [436_001.625, -723_411.125])
        c.confirm_chinese_edit_task(**confirmed(actual))
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [436_002.875, -723_411.125])
        self.assertEqual(c.document.selection, (b,))

    def test_no_service_discovery_fallback_or_alias_destinations(self):
        offline = Mock()
        c = Commands(model_suggestion_transport=offline)
        for protocol in ("Claude", "chat", None, [], False):
            with self.subTest(protocol=protocol):
                self.refuse("MODEL_PROTOCOL_INVALID", self.prepare, c, protocol=protocol)
        for address in (ENDPOINT, "https://mirror.example/v1/messages", "https://api.anthropic.com.evil.example/v1/messages",
                        "https://api.anthropic.com:444/v1/messages", "https://proxy@api.anthropic.com/v1/messages",
                        CLAUDE_URL+"?key=none", CLAUDE_URL+"#frag", CLAUDE_URL+"/", "https://api.anthropic.com/v1/%6dessages",
                        "http://api.anthropic.com/v1/messages", "https://api.anthropic.com/v1/messages/../messages"):
            with self.subTest(address=address):
                self.refuse("MODEL_ENDPOINT_INVALID", self.prepare, c, destination=address)
        self.refuse("MODEL_ENDPOINT_INVALID", c.prepare_model_suggestion, PROMPT, endpoint=CLAUDE_URL, model=MODEL, **self.at(c))
        for secret in ("2026-10-21", "anthropic-version"):
            self.refuse("MODEL_TOKEN_INVALID", c.send_model_suggestion, **approve(self.prepare(c), key=secret))
        offline.assert_not_called()

    def test_response_is_single_plain_end_turn_and_protocol_never_falls_back(self):
        offline = Mock()
        c = Commands(model_suggestion_transport=offline)
        self.fixture(c)
        expected = {"task": OFFER}
        for response, code in (
            (messages(expected), None),
            (messages({"task": None}), "MODEL_NO_SUGGESTION"),
            (completion(expected), "MODEL_REPLY_INVALID"),
            (messages(expected, status=302), "MODEL_STATUS_REFUSED"),
            (messages(expected, status=401), "MODEL_AUTH_REFUSED"),
            (messages(expected, status=429), "MODEL_RATE_LIMITED"),
            (messages(expected, envelope={"stop_reason": "max_tokens"}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"stop_reason": "tool_use"}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"stop_sequence": "secret provider detail"}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"stop_details": {"message": "secret provider detail"}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"container": {"id": "container_fixture"}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"usage": {"server_tool_use": {"web_fetch_requests": 1}}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"usage": {"output_tokens_details": {"thinking_tokens": False}}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"usage": {"output_tokens_details": {"thinking_tokens": 2}}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"usage": {"new_tool_field": {}}}), "MODEL_REPLY_INVALID"),
            (messages(expected, envelope={"content": [{"type": "thinking"}, {"type": "text", "text": "{}"}]}), "MODEL_REPLY_INVALID"),
            (messages(expected, block={"type": "tool_use", "name": "local_file"}), "MODEL_REPLY_INVALID"),
            (messages(expected, block={"text": ' {"task":null,"task":null} '}), "MODEL_REPLY_INVALID"),
            (messages(expected, block={"citations": [{"type": "unsupported"}]}), "MODEL_REPLY_INVALID"),
            (messages({"task": "把图层「凭空编造」的直线平移 X0毫米，Y-2毫米"}), "MODEL_TARGET_UNGROUNDED"),
        ):
            with self.subTest(response=response, expected=code):
                offline.reset_mock(return_value=True)
                offline.return_value = response
                review = self.prepare(c)
                before = self.state(c)
                if code is None:
                    self.assertEqual(c.send_model_suggestion(**approve(review))["task"], OFFER)
                else:
                    status = self.refuse(code, c.send_model_suggestion, **approve(review))
                    self.assertNotIn("secret provider detail", status)
                    self.assertNotIn(TOKEN, status)
                self.assertEqual(self.state(c), before)
                self.refuse("MODEL_TICKET_UNAVAILABLE", c.send_model_suggestion, **approve(review))
                offline.assert_called_once()
        offline.return_value = messages(expected)
        old = c.prepare_model_suggestion(PROMPT, endpoint=ENDPOINT, model=MODEL, **self.at(c))
        self.assertEqual(old["protocol"], "chat-completions")
        self.assertEqual(old["headers"], {})
        self.refuse("MODEL_REPLY_INVALID", c.send_model_suggestion, **approve(old))

    def test_actual_shared_https_writes_one_native_request_with_tls_doubles(self):
        c = Commands(model_suggestion_transport=suggestion.HTTPSChatTransport())
        reviewed = self.prepare(c)
        raw, encrypted, link, tls_context = Mock(), Mock(), Mock(), Mock()
        tls_context.wrap_socket.return_value = encrypted
        response = Mock(status=200, headers=Message())
        wire_reply = messages({"task": OFFER}).body
        response.headers.add_header("Content-Type", "application/json")
        response.headers.add_header("Content-Length", str(len(wire_reply)))
        response.read1.side_effect = [wire_reply, b""]
        link.getresponse.return_value.__enter__ = Mock(return_value=response)
        link.getresponse.return_value.__exit__ = Mock(return_value=False)
        sock = suggestion.socket
        dns_record = (sock.AF_INET, sock.SOCK_STREAM, sock.IPPROTO_TCP, "", ("8.8.4.4", 443))
        with (patch.object(sock, "getaddrinfo", return_value=[dns_record]) as resolve,
              patch.object(sock, "socket", return_value=raw),
              patch.object(suggestion.ssl, "SSLContext", return_value=tls_context),
              patch.object(suggestion.http.client, "HTTPConnection", return_value=link) as make_connection):
            answer = c.send_model_suggestion(**approve(reviewed))
        self.assertEqual(answer["task"], OFFER)
        resolve.assert_called_once()
        self.assertEqual(resolve.call_args.args[:2], ("api.anthropic.com", 443))
        tls_context.wrap_socket.assert_called_once_with(raw, server_hostname="api.anthropic.com", do_handshake_on_connect=False)
        make_connection.assert_called_once_with("api.anthropic.com", 443)
        raw.connect.assert_called_once_with(("8.8.4.4", 443))
        link.request.assert_called_once_with("POST", "/v1/messages", body=reviewed["body_utf8"].encode(), headers={
            "Authorization": "Bearer "+TOKEN, "anthropic-version": "2026-10-21", "Content-Type": "application/json",
            "Accept": "application/json", "Accept-Encoding": "identity", "Connection": "close",
        })
