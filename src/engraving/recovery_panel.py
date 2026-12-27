"""Local-only periodic checkpoints and a separate, read-only recovery workspace."""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QPushButton, QVBoxLayout)
from shiboken6 import isValid

from .canvas import Canvas
from .document import Drawing, WorkbenchError
from .recovery import RecoveryStore, document_stamp

MENU_TITLE = "查看工程恢复副本…"
_INTERVAL_MS = 5000


def _label(name):
    label = QLabel(objectName=name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _button(title, name):
    button = QPushButton(title, objectName=name)
    button.setAutoDefault(False)
    return button


class RecoveryReview(QDialog):
    def __init__(self, controller):
        super().__init__(controller.window)
        self.controller = controller
        self.setObjectName("recoveryReview")
        self.setWindowTitle("本机恢复副本（只读）")
        self.setModal(False)
        self.resize(860, 640)
        self.rows = QListWidget(objectName="recoveryRows")
        self.summary = _label("recoverySummary")
        self.details = _label("recoveryDetails")
        self.feedback = _label("recoveryFeedback")
        self.canvas = Canvas()
        self.canvas.setObjectName("recoveryCanvas")
        self.canvas.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.canvas.setMinimumHeight(180)
        self.preview = _button("预览所选恢复副本", "recoveryPreview")
        self.copy = _button("另存为全新工程…", "recoverySaveCopy")
        self.refresh_button = _button("刷新记录", "recoveryRefresh")
        self.checkpoint = _button("立即记录当前未保存图纸", "recoveryCheckpoint")
        ignore = _button("忽略（保留副本）", "recoveryIgnore")
        controls = QHBoxLayout()
        for button in (self.refresh_button, self.checkpoint, self.preview, self.copy, ignore):
            controls.addWidget(button)
        layout = QVBoxLayout(self)
        header = _label("recoveryHeader")
        header.setText("原图和当前工程不会被自动恢复、覆盖或保存。另存后须由你另行打开。")
        layout.addWidget(header)
        layout.addWidget(self.summary)
        layout.addWidget(self.rows)
        layout.addWidget(self.details)
        layout.addWidget(self.canvas, 3)
        layout.addWidget(self.feedback)
        layout.addLayout(controls)
        self.entries = ()
        self.reviewed = None
        self._generation = 0
        self._saving = False
        self.rows.currentRowChanged.connect(self._selection_changed)
        self.refresh_button.clicked.connect(self.reload)
        self.checkpoint.clicked.connect(self._checkpoint)
        self.preview.clicked.connect(self._preview)
        self.copy.clicked.connect(self._save)
        ignore.clicked.connect(self.close)
        self._selection_changed(-1)

    def _selected(self):
        index = self.rows.currentRow()
        return self.entries[index] if 0 <= index < len(self.entries) else None

    def _selection_changed(self, _index):
        self._generation += 1
        self.reviewed = None
        self.copy.setEnabled(False)
        self.preview.setEnabled(self._selected() is not None and not self._saving)
        self.details.setText("先明确选择一条记录并预览，确认实际图纸后才可另存。")
        self.canvas.render(Drawing(), (), fit=True)

    def _alive(self, generation, selected):
        return (isValid(self) and self.isVisible() and not self.isMinimized()
                and self.controller.window.isVisible() and not self.controller.window.isMinimized()
                and generation == self._generation and self._selected() is selected
                and self.controller.dialog is self)

    def reload(self):
        self._selection_changed(-1)
        self.entries = ()
        with QSignalBlocker(self.rows):
            self.rows.clear()
            try:
                report = self.controller.store.scan()
            except WorkbenchError as error:
                self.summary.setText(f"{error.code}：恢复记录暂不可读取，原件不变。")
            else:
                self.entries = report.entries
                self.summary.setText(f"已发现 {len(report.entries)} 份完成清单；"
                                     f"无效 {report.invalid_count}，未完整发布 {report.incomplete_count}。"
                                     "具体工程须预览后核验；未删除残留件。")
                for row in self.entries:
                    name = row.project_name or row.source_name or "未命名工程"
                    self.rows.addItem(f"{row.captured_utc} · 修订 {row.revision} · {name} · {row.snapshot_id[:8]}")
        self.rows.setCurrentRow(-1)
        self._selection_changed(-1)
        self.feedback.setText(self.controller.status)

    def _checkpoint(self):
        if self._saving:
            return
        self.controller.tick(force=True)
        self.reload()

    def _preview(self):
        selected = self._selected()
        if selected is None or self._saving:
            return
        self._selection_changed(self.rows.currentRow())
        generation = self._generation
        try:
            drawing = self.controller.store.read(selected)
            conflict = self.controller.store.conflict(selected)
        except WorkbenchError as error:
            if self._alive(generation, selected):
                self.details.setText(f"{error.code}：本记录无法可靠预览，未修改原件。")
            return
        if not self._alive(generation, selected):
            return
        self.canvas.render(drawing, (), fit=True)
        if not self._alive(generation, selected):
            return
        self.details.setText(f"捕获时间（UTC）{selected.captured_utc} · 旧工程修订 {selected.revision} · mm\n"
                             f"{len(drawing.entities)} 个对象，{len(drawing.layers)} 个图层，"
                             f"{len(drawing.height_grids)} 个高度网格，{len(drawing.cam_operations)} 道已存工序。\n"
                             f"{conflict}。\n只读显示可见二维图形；其余已存数据随工程副本保留。"
                             "历史栈、旧选择、命令和 AI 票据不恢复。")
        self.reviewed = selected
        self.copy.setEnabled(True)

    def _save(self):
        selected = self.reviewed
        generation = self._generation
        window = self.controller.window
        if selected is None or self._saving or not self._alive(generation, selected):
            return
        before = window._file_context()
        self._saving = True
        self.copy.setEnabled(False)

        def current():
            if not self._alive(generation, selected) or self.reviewed is not selected:
                raise WorkbenchError("RECOVERY_CHANGED", "恢复选择已变化，请重新预览。")
            window._check_file_context(before)

        try:
            filename, _ = QFileDialog.getSaveFileName(
                self, "另存恢复副本", str(window.workspace / "恢复副本.cad.json"),
                "工作台工程 (*.cad.json)", options=QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return
            current()
            destination = Path(filename if filename.lower().endswith(".cad.json") else filename + ".cad.json")
            self.controller.store.save_copy(selected, destination, confirm_current=current)
            if self._alive(generation, selected):
                self.feedback.setText("已另存恢复工程。原工程和当前窗口不变；可通过普通打开另行查看。")
        except WorkbenchError as error:
            if self._alive(generation, selected):
                if error.code == "RECOVERY_COPY_READBACK":
                    self.feedback.setText("新副本已写入但未完成读回；请核对新文件，不要再次覆盖。原工程不变。")
                else:
                    self.feedback.setText(f"{error.code}：另存未确认完成，请核对目标。原工程不会被覆盖。")
        finally:
            self._saving = False
            if self._alive(generation, selected) and self.reviewed is selected:
                self.copy.setEnabled(True)
            elif isValid(self):
                self.preview.setEnabled(self._selected() is not None)

    def hideEvent(self, event):
        self._selection_changed(-1)
        super().hideEvent(event)

    def changeEvent(self, event):
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and hasattr(self, "entries")):
            self._selection_changed(-1)
        super().changeEvent(event)


class RecoveryController(QObject):
    """At most one attempt per actual dirty drawing change; no remote retry/replay."""

    def __init__(self, window, store: RecoveryStore):
        super().__init__(window)
        self.window, self.store = window, store
        self.dialog = None
        self.status = "恢复副本尚未记录；普通保存仍需明确执行。"
        self._last_attempt = None
        self._last_retire = None
        self._busy = False
        self._stopped = False
        self.timer = QTimer(self)
        self.timer.setInterval(_INTERVAL_MS)
        self.timer.timeout.connect(self.tick)
        window._document_refreshed.connect(self.observe)
        self.timer.start()

    def observe(self):
        if self._stopped or self._busy:
            return
        doc = self.window.commands.document
        stamp = document_stamp(doc)
        if not doc.dirty and stamp != self._last_retire:
            self._last_retire = stamp
            if doc.id in self.store._owned:
                if self.store.retire_owned(doc.id):
                    self._report("当前图纸已回到保存状态；本次会话的旧恢复记录已撤下。")
                else:
                    self._report("旧恢复记录未能撤下，可能仍列在本机记录中。", failure=True)

    def _report(self, message, *, failure=False):
        self.status = message
        if failure:
            self.window.status.setText(message)
        if self.dialog is not None and isValid(self.dialog) and self.dialog.isVisible():
            self.dialog.feedback.setText(message)

    def tick(self, force=False):
        if self._stopped or self._busy:
            return
        self.observe()
        commands = self.window.commands
        stamp = document_stamp(commands.document)
        if not commands.document.dirty:
            if force:
                self._report("当前工程没有未保存的编辑，无需生成恢复副本。")
            return
        if not force and self._last_attempt == stamp:
            return
        self._last_attempt = stamp
        self._busy = True
        try:
            row = self.store.checkpoint(commands)
            if row is not None:
                self._report(f"恢复副本已记录（UTC {row.captured_utc}，修订 {row.revision}）；原件未保存。")
        except WorkbenchError as error:
            self._report(f"{error.code}：恢复记录未完成；请正常保存，已有完整记录保留。", failure=True)
        finally:
            self._busy = False
        self.observe()

    def discard_document(self, document_id):
        if self.store.retire_owned(document_id):
            self._report("已明确放弃旧工程；本次会话所属的旧恢复记录已撤下。")

    def open_review(self):
        if self._stopped:
            return
        if self.dialog is None:
            self.dialog = RecoveryReview(self)
        self.dialog.showNormal()
        self.dialog.raise_()
        self.dialog.reload()

    def startup_offer(self):
        if self._stopped or not self.window.isVisible():
            return
        try:
            report = self.store.scan()
        except WorkbenchError as error:
            self._report(f"{error.code}：本机恢复记录暂不可读取；原工程不变。", failure=True)
            return
        if report.entries or report.invalid_count or report.incomplete_count:
            self.open_review()

    def stop(self):
        self._stopped = True
        self.timer.stop()
