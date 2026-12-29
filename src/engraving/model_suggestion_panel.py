"""Desktop consent and manual handoff for model text suggestions."""

from threading import Thread

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .document import WorkbenchError
from .model_suggestion import CLAUDE_ENDPOINT, CLAUDE_PROTOCOL, ERRORS, PROTOCOL, SessionRoute
from .relief_finishing_panel import _text

_PREFIX = "chineseTaskModel"
_FAILURE = "本次模型建议无法完成；未执行编辑。"
_ENTER = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
_PROTOCOL_LABELS = {PROTOCOL: "OpenAI-compatible Chat Completions", CLAUDE_PROTOCOL: "Claude Messages"}


class _ParameterLine(QLineEdit):
    """Return in a credential or provider field must not click a dialog default."""

    def event(self, event):
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and event.key() in _ENTER:
            event.accept()
            return True
        return super().event(event)


def _button(name, caption):
    button = QPushButton(caption, objectName=_PREFIX + name)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def _plain(name, accessible, *, readonly=False):
    widget = QPlainTextEdit(objectName=_PREFIX + name)
    widget.setAccessibleName(accessible)
    widget.setTabChangesFocus(True)
    widget.setReadOnly(readonly)
    return widget


def _identity(review):
    return review["review_id"], review["review_hash"]


def _context(report):
    return report["document_id"], report["revision"], report["selection_epoch"]


def _run_exchange(exchange):
    """No Qt or Commands objects may be captured by the transport worker."""
    try:
        exchange.run()
    except Exception:
        exchange.abort("MODEL_NETWORK_FAILURE")


class ModelSuggestionPanel(QWidget):
    def __init__(self, host):
        super().__init__(objectName=_PREFIX + "Panel")
        self.host, self.commands = host, host.commands
        self.review = self.response = self._exchange = self._replacement = None
        self._generation = 0
        self._starting = self._sent = False
        self._timer = QTimer(self, objectName=_PREFIX + "Watch")
        self._timer.setInterval(45)
        self._timer.timeout.connect(self.poll)

        self.protocol = QComboBox(objectName=_PREFIX + "Protocol")
        for key, label in _PROTOCOL_LABELS.items():
            self.protocol.addItem(label, key)
        self.endpoint = _ParameterLine(objectName=_PREFIX + "Endpoint")
        self.endpoint.setPlaceholderText("填写你的完整 HTTPS Chat Completions 地址")
        self.model = _ParameterLine(objectName=_PREFIX + "Name")
        self.model.setPlaceholderText("填写该服务要求的模型名")
        self.token = _ParameterLine(objectName=_PREFIX + "Token")
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setInputMethodHints(Qt.InputMethodHint.ImhHiddenText | Qt.InputMethodHint.ImhSensitiveData
                                      | Qt.InputMethodHint.ImhNoPredictiveText | Qt.InputMethodHint.ImhNoAutoUppercase)
        self.token.setPlaceholderText("本次凭据，不保存")
        self.prompt = _plain("Prompt", "只手工输入这一次要外发的文字")
        self.prompt.setPlaceholderText("只填写愿意发送的文字，用「」写明确切图层名或完整对象 ID。不会自动读取图纸。")
        self.prompt.setMaximumHeight(74)
        self.destination = _text(_PREFIX + "Destination", "尚未生成本次外发审阅。")
        self.body = _plain("Body", "将外发的精确 UTF-8 正文，不含认证令牌", readonly=True)
        self.body.setPlaceholderText("先核对目的地址、模型和实际正文。生成预检不会联网。")
        self.result = _plain("Result", "模型文字建议，未查找或执行", readonly=True)
        self.result.setPlaceholderText("还没有可带入中文编辑的建议。")
        self.result.setMaximumHeight(76)
        self.existing = _plain("ExistingDraft", "当前手工编辑草稿，尚未替换", readonly=True)
        self.existing.setMaximumHeight(76)
        self.status = _text(_PREFIX + "Status")
        self.remember_button = _button("RememberRoute", "记住本窗口服务设置")
        self.recall_button = _button("RecallRoute", "载入服务设置")
        self.forget_button = _button("ForgetRoute", "忘记服务设置")
        self.remember_button.setToolTip("仅记住协议、公开服务地址和模型名；不保存密钥、内容或授权，不写入磁盘。")
        self.prepare_button = _button("Prepare", "预览本次外发内容")
        self.send_button = _button("Send", "明确同意并发送一次")
        self.cancel_button = _button("Cancel", "取消本次建议")
        self.adopt_button = _button("Adopt", "带入中文编辑")
        self.replace_button = _button("Replace", "明确替换手工草稿")
        self.keep_button = _button("KeepDraft", "保留手工草稿")
        self._replace_controls = QWidget(objectName=_PREFIX + "Replacement")
        replace = QVBoxLayout(self._replace_controls)
        replace.setContentsMargins(0, 0, 0, 0)
        replace.addWidget(_text(_PREFIX + "ReplacePrompt", "中文编辑已有手工草稿。下面是尚未替换、不会外发的原文。"))
        replace.addWidget(self.existing)
        replace.addLayout(self._row(self.replace_button, self.keep_button))
        self._replace_controls.hide()

        form = QFormLayout()
        form.addRow("协议", self.protocol)
        form.addRow("服务地址", self.endpoint)
        form.addRow("模型", self.model)
        form.addRow("本次认证令牌", self.token)
        for field in (self.protocol, self.endpoint, self.model, self.token):
            label = form.labelForField(field)
            label.setBuddy(field)
            field.setAccessibleName(label.text())
        layout = QVBoxLayout(self)
        layout.addWidget(_text(_PREFIX + "Privacy",
                         "模型只建议文字，不读工程、不查找或改图。仅发送你审阅并同意的手填文字和固定说明；"
                         "服务可能留存或计费，取消不能撤回已经发送的内容。"))
        layout.addLayout(form)
        layout.addLayout(self._row(self.remember_button, self.recall_button, self.forget_button))
        layout.addWidget(self.prompt)
        layout.addLayout(self._row(self.prepare_button, self.send_button, self.cancel_button))
        layout.addWidget(self.destination)
        layout.addWidget(self.body, 1)
        layout.addWidget(self.result)
        layout.addLayout(self._row(self.adopt_button))
        layout.addWidget(self._replace_controls)
        layout.addWidget(self.status)

        self.protocol.currentIndexChanged.connect(self._protocol_changed)
        self.endpoint.textChanged.connect(self._address_changed)
        self.model.textChanged.connect(self._input_changed)
        self.prompt.textChanged.connect(self._input_changed)
        self.token.textChanged.connect(self._input_changed)
        self.remember_button.clicked.connect(self._remember_route)
        self.recall_button.clicked.connect(self._recall_route)
        self.forget_button.clicked.connect(self._forget_route)
        self.prepare_button.clicked.connect(self._prepare)
        self.send_button.clicked.connect(self._send)
        self.cancel_button.clicked.connect(self._cancel)
        self.adopt_button.clicked.connect(self._adopt)
        self.replace_button.clicked.connect(self._replace)
        self.keep_button.clicked.connect(self._keep)
        self.update_controls()

    @staticmethod
    def _row(*buttons):
        row = QHBoxLayout()
        for button in buttons:
            row.addWidget(button)
        row.addStretch()
        return row

    def _relevant(self):
        return self.host.owned() and self.host.tabs.currentWidget() is self

    def _active(self):
        return self._relevant() and not self.host.window._switching_command and self.host.active()

    def _current_report(self, report):
        return report is not None and self.host.window._context_stamp() == _context(report)

    def _ready(self):
        return (self._relevant() and self.host.visible() and not self.host.window._switching_command
                and self.host.window._operation_context == self.host.window._context_stamp()
                and not self.host.edit_running and not self.host.dxf.running)

    def _fields_complete(self):
        return (self.protocol.currentData() in _PROTOCOL_LABELS
                and all(field.strip() for field in (self.endpoint.text(), self.model.text(), self.prompt.toPlainText())))

    def update_controls(self):
        if not self.host.owned():
            return
        ready = self._ready()
        busy_here = self._starting or self._exchange is not None
        has_review = self.review is not None and not self._sent
        route = getattr(self.host.window, "_a219_session_route", None)
        idle = ready and not busy_here and self.review is None and self.response is None
        self.remember_button.setEnabled(idle and bool(self.endpoint.text() and self.model.text()))
        self.recall_button.setEnabled(idle and route is not None and not any(
            field.text() for field in (self.endpoint, self.model, self.token)))
        self.forget_button.setEnabled(ready and not busy_here and route is not None)
        self.prepare_button.setEnabled(ready and not busy_here and self._fields_complete())
        self.send_button.setEnabled(ready and not busy_here and has_review and bool(self.token.text()))
        self.cancel_button.setEnabled(ready and (self.review is not None or self.response is not None
                                                or busy_here or bool(self.token.text())))
        self.adopt_button.setEnabled(ready and not busy_here and self.response is not None and self._replacement is None)
        replace = ready and self._replacement is not None and self.response is not None
        self.replace_button.setEnabled(replace)
        self.keep_button.setEnabled(replace)
        for field in (self.protocol, self.endpoint, self.model, self.prompt, self.token):
            field.setEnabled(ready)
        if ready and (has_review or self._exchange is not None or self.response is not None):
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _remember_route(self):
        if not self._active() or not self.remember_button.isEnabled():
            return
        destination, model = self.endpoint.text(), self.model.text()
        if self._secret_in((destination, model)):
            self.status.setText("本次凭据出现在服务设置中，不能记住。")
            return
        try:
            route = SessionRoute.from_fields(self.protocol.currentData(), destination, model)
        except WorkbenchError as fault:
            self.status.setText(ERRORS.get(fault.code, _FAILURE))
            return
        if self._secret_in((route.destination, route.model)):
            self.status.setText("规范服务设置含本次凭据，不能记住。")
            return
        self.host.window._a219_session_route = route
        self.status.setText("仅记住本窗口的协议、地址和模型。未保存凭据、文字或许可，未联网。")
        self.update_controls()

    def _recall_route(self):
        if not self._active() or not self.recall_button.isEnabled():
            return
        route = getattr(self.host.window, "_a219_session_route", None)
        if route is None or any(field.text() for field in (self.endpoint, self.model, self.token)):
            return  # Never replace another destination, draft service name or credential.
        self.protocol.setCurrentIndex(self.protocol.findData(route.protocol))
        self.endpoint.setText(route.destination)
        self.model.setText(route.model)
        self.status.setText("已载入本窗口的服务设置，未联网。请重新填写本次凭据并审阅。")
        self.update_controls()

    def _forget_route(self):
        if not self._active() or not self.forget_button.isEnabled():
            return
        self.host.window._a219_session_route = None
        self.retire(message="已忘记保存的服务设置，并撤回本次许可。当前手填的地址和模型仍可编辑。")

    def _forget_token(self):
        # Programmatic setText resets the undo buffer; this is not a user edit of the credential.
        with QSignalBlocker(self.token):
            self.token.setText("")

    def _dismiss(self, review):
        if review is not None:
            self.commands.cancel_model_suggestion(*_identity(review))

    def _clear_replacement(self):
        self._replacement = None
        self.existing.clear()
        self._replace_controls.hide()

    def retire(self, *, forget_token=True, message=""):
        self._generation += 1
        old, self.review = self.review, None
        self.response = self._exchange = None
        self._sent = False
        self._dismiss(old)
        if forget_token:
            self._forget_token()
        self._clear_replacement()
        self.destination.setText("尚未生成本次外发审阅。")
        self.body.clear()
        self.result.clear()
        self.status.setText(message)
        self.update_controls()

    def _protocol_changed(self, *_):
        with QSignalBlocker(self.endpoint), QSignalBlocker(self.model):
            self.endpoint.setText("")
            self.model.setText("")
        claude = self.protocol.currentData() == CLAUDE_PROTOCOL
        self.endpoint.setPlaceholderText(f"手填 {CLAUDE_ENDPOINT}" if claude
                                         else "填写你的完整 HTTPS Chat Completions 地址")
        self.token.setPlaceholderText("本次 Claude Developer API key，不保存" if claude else "本次凭据，不保存")
        self.retire(message="协议已改变，原审阅与建议已清除。请重新填写地址、模型和本次凭据。")

    def _address_changed(self, *_):
        prior = self.review or self.response
        self.retire(message="服务地址已改变，请重新填写本次凭据并审阅。" if prior else "")

    def _input_changed(self, *_):
        prior = self.review or self.response
        self.retire(forget_token=False, message="输入或凭据已改变，请重新审阅实际外发内容。" if prior else "")

    def _cancel(self):
        if self._active() and self.cancel_button.isEnabled():
            self.retire(message="本次许可和建议已清除；已发送的字节无法撤回。")

    def _report_failure(self, fault):
        # Display only messages we own, never exception text, headers, or raw replies.
        code = fault.code
        if type(code) is str and code in ERRORS:
            text = f"{code}：{ERRORS[code]}"
        elif code in ("STALE_DOCUMENT", "STALE_SELECTION"):
            text = "工程或选区已改变；本次许可和建议已失效。"
        else:
            text = _FAILURE
        self.retire(message=text)

    def _secret_in(self, fields):
        secret = self.token.text()
        return bool(secret and any(secret in text for text in fields))

    def _prepare(self):
        if not self._active() or not self.prepare_button.isEnabled():
            return
        self.retire(forget_token=False)
        stamp = self._generation
        protocol = self.protocol.currentData()
        address, model, prompt = self.endpoint.text(), self.model.text(), self.prompt.toPlainText()
        if self._secret_in((address, model, prompt)):
            self.retire(message="凭据值出现在服务地址、模型或手填文字里；请移除后再审阅。")
            return
        doc, revision, epoch = self.host.window._context_stamp()
        try:
            review = self.commands.prepare_model_suggestion(prompt, endpoint=address, model=model, document_id=doc,
                                expected_revision=revision, expected_selection_epoch=epoch, protocol=protocol)
        except WorkbenchError as fault:
            if self._active() and stamp == self._generation:
                self._report_failure(fault)
            return
        except Exception:
            if self._active() and stamp == self._generation:
                self.retire(message=_FAILURE)
            return
        if not self._active() or stamp != self._generation or not self._current_report(review):
            self._dismiss(review)
            return
        headers = tuple(f"{name}: {value}" for name, value in review["headers"].items())
        if self._secret_in((review["endpoint"], review["model"], review["body_utf8"], *headers)):
            self._dismiss(review)
            self.retire(message="实际预览内出现本次凭据，未显示或发送。")
            return
        self.review = review
        purpose = (f"{review['method']} {review['endpoint']}\n"
                   f"协议：{_PROTOCOL_LABELS[review['protocol']]} · 模型：{review['model']}")
        self.destination.setText("\n".join((purpose, *headers, f"实际正文 SHA-256：{review['body_sha256']}")))
        self.body.setPlainText(review["body_utf8"])
        self.status.setText("这是实际外发正文，尚未请求。核对后可明确同意一次。")
        self.update_controls()

    def _send(self):
        if not self._active() or not self.send_button.isEnabled() or self.review is None or self._starting:
            return
        pending, stamp = self.review, self._generation
        if (pending["protocol"] != self.protocol.currentData() or not self._current_report(pending)
                or not self.commands.model_suggestion_review_is_current(*_identity(pending))):
            self.retire(message="本次外发审阅已过期或被替换，请重新审阅。")
            return
        self._starting = self._sent = True
        self.update_controls()
        secret = self.token.text()
        self._forget_token()
        try:
            exchange = self.commands.begin_model_suggestion(*_identity(pending), api_token=secret, authorized=True,
                                document_id=pending["document_id"], expected_revision=pending["revision"],
                                expected_selection_epoch=pending["selection_epoch"])
        except WorkbenchError as fault:
            if self._active() and stamp == self._generation:
                self._report_failure(fault)
        except Exception:
            if self._active() and stamp == self._generation:
                self.retire(message=_FAILURE)
        else:
            if not self._active() or stamp != self._generation or self.review is not pending or not self._current_report(pending):
                self._dismiss(pending)
                return
            self._exchange = exchange
            self.status.setText("本次建议正在请求，可以取消；不会自动改图。")
            try:
                Thread(target=_run_exchange, args=(exchange,), name="desktop-model-suggestion", daemon=True).start()
            except Exception:
                self.retire(message=_FAILURE)
        finally:
            del secret
            self._starting = False
            self.update_controls()

    def poll(self):
        if not self._active():
            if self.review is not None or self.response is not None or self._exchange is not None:
                self.retire()
            return
        pending = self.review
        if pending is not None and (not self._current_report(pending) or (
                not self._sent and not self.commands.model_suggestion_review_is_current(*_identity(pending)))):
            self.retire(message="本次外发审阅或建议已失效，请重新审阅。")
            return
        exchange = self._exchange
        if exchange is not None and (exchange.done or exchange.code is not None):
            stamp = self._generation
            self._exchange = None
            try:
                response = self.commands.finish_model_suggestion(exchange)
            except WorkbenchError as fault:
                if self._active() and stamp == self._generation:
                    self._report_failure(fault)
            except Exception:
                if self._active() and stamp == self._generation:
                    self.retire(message=_FAILURE)
            else:
                if (self._active() and stamp == self._generation and self.review is pending
                        and self._current_report(response)):
                    self.response = response
                    self.result.setPlainText(response["task"])
                    self.status.setText("只得到文字建议。请核对目标和数值；带入后仍须手动查找、预览和确认。")
        self.update_controls()

    def _adopt(self):
        if not self._active() or not self.adopt_button.isEnabled() or not self._current_report(self.response):
            return
        response = self.response
        existing = self.host.task.toPlainText()
        if existing and existing != response["task"]:
            self._replacement = response, existing
            self.existing.setPlainText(existing)
            self._replace_controls.show()
            self.update_controls()
        else:
            self._apply(response, existing)

    def _replace(self):
        if not self._active() or not self.replace_button.isEnabled() or self._replacement is None:
            return
        response, original = self._replacement
        self._apply(response, original)

    def _keep(self):
        if self._active() and self.keep_button.isEnabled():
            self._clear_replacement()
            self.status.setText("保留原手工草稿；没有带入建议。")
            self.update_controls()

    def _apply(self, response, original):
        if (not self._active() or not self._ready() or self.response is not response or not self._current_report(response)
                or self.host.task.toPlainText() != original):
            # Another editor or native revision won the race. Never replace a different draft.
            self._clear_replacement()
            self.update_controls()
            return
        task = response["task"]
        if task != original:
            self.host.task.setPlainText(task)  # Only a local text field; no execution or automatic resolve.
        if self._active():  # Re-entrant callbacks must not reopen/take ownership of a retired wizard.
            self.host.tabs.setCurrentWidget(self.host.edit_page)
            self.host.task.setFocus()
