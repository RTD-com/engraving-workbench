"""Desktop entry point for the read-only paired plaque archive verifier."""

from pathlib import Path
from re import fullmatch

from PySide6.QtCore import QFileSystemWatcher, Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from .document import WorkbenchError
from .paired_plaque_check import SUFFIX as CHECK_SUFFIX
from .paired_plaque_setup import SUFFIX as RECIPE_SUFFIX, workspace_filename


MENU_TITLE = "复核双木牌交接清单…"
_INSTRUCTIONS = "选择原清单和原配方，分别输入保存时记录的 SHA-256。不会自动采信新计算的摘要。"
_CHANGED = "工程、文件或输入已变化，请重新复核。"
_FILES = {"check": ("交接清单", CHECK_SUFFIX), "recipe": ("原配方", RECIPE_SUFFIX)}
_STAGES = {"engraving_line_and_semicircle": "刻纹", "holes_and_outer_profile": "孔与外形"}


def open_paired_plaque_check(window):
    dialog = window._paired_plaque_check_dialog
    if dialog is None:
        dialog = PairedPlaqueCheckDialog(window)
        window._paired_plaque_check_dialog = dialog

        def clear_reference(_):
            if window._paired_plaque_check_dialog is dialog:
                window._paired_plaque_check_dialog = None

        dialog.finished.connect(clear_reference)
        window._document_refreshed.connect(dialog.refresh_source)
    dialog.refresh_source()
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _file_stamp(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class PairedPlaqueCheckDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("pairedPlaqueCheckDialog")
        self.setWindowTitle("加工 · 复核双木牌交接清单")
        self.setMinimumSize(370, 310)
        self.resize(660, 490)
        self.epoch = 0
        self.seen_stamp = self._stamp()
        self.closed = False
        self.busy = False
        self.verified = None
        self.watched = frozenset()
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._file_changed)

        layout = QVBoxLayout(self)
        description = _label("只读对照当前 CAD，不保存图纸、工序或设备文件。")
        layout.addWidget(description)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll)
        form_host = QWidget()
        self.scroll.setWidget(form_host)
        form = QFormLayout(form_host)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.paths, self.digests, self.choices = {}, {}, {}
        for key, (title, _) in _FILES.items():
            selector = self.paths[key] = QLineEdit()
            selector.setReadOnly(True)
            selector.setPlaceholderText("尚未选择")
            selector.setAccessibleName(f"{title}文件名")
            selector.setObjectName(f"pairedCheck_{key}_name")
            choose = self.choices[key] = QPushButton("选择…")
            choose.setObjectName(f"pairedCheck_{key}_choose")
            choose.setAccessibleName(f"选择{title}")
            choose.clicked.connect(lambda checked=False, part=key: self.choose_file(part))
            file_row = QHBoxLayout()
            file_row.addWidget(selector, 1)
            file_row.addWidget(choose)
            form.addRow(title, file_row)

            digest = self.digests[key] = QLineEdit()
            digest.setMaxLength(128)
            digest.setAccessibleName(f"原可信{title} SHA-256")
            digest.setObjectName(f"pairedCheck_{key}_digest")
            digest.setPlaceholderText("填原来记录的 64 位摘要")
            form.addRow(f"{title} SHA-256", digest)
        self.verify = QPushButton("复核两件")
        self.verify.setObjectName("pairedCheckVerify")
        self.verify.clicked.connect(self.verify_now)
        form.addRow(self.verify)
        self.status = _label()
        self.status.setObjectName("pairedCheckStatus")
        form.addRow(self.status)
        self.result_rows = [_label(), _label()]
        for index, label in enumerate(self.result_rows, 1):
            label.setObjectName(f"pairedCheckResult{index}")
            form.addRow(label)
        for field in (*self.paths.values(), *self.digests.values()):
            field.textChanged.connect(self._inputs_changed)
        self.finished.connect(self._finish)
        self._invalidate(_INSTRUCTIONS)

    def _stamp(self):
        doc = self.window.commands.document
        return doc.id, doc.revision, doc.project_path

    def _can_verify(self):
        return (not self.closed and not self.busy and all(field.text() for field in self.paths.values())
                and all(fullmatch(r"[0-9a-fA-F]{64}", field.text()) for field in self.digests.values()))

    def _invalidate(self, message):
        self.epoch += 1
        self.verified = None
        self.watched = frozenset()
        if paths := self.watcher.files():
            self.watcher.removePaths(paths)
        for row in self.result_rows:
            row.clear()
            row.hide()
        self.status.setText(message)
        self.verify.setEnabled(self._can_verify())

    def _inputs_changed(self):
        self._invalidate(_INSTRUCTIONS)

    def _file_changed(self, name):
        if Path(name) in self.watched:
            self._invalidate("清单或配方文件已变化，请用原可信摘要重新复核。")

    def refresh_source(self):
        stamp = self._stamp()
        if self.seen_stamp != stamp:
            self.seen_stamp = stamp
            self._invalidate("工程或图层已变化，请重新复核。")

    def _finish(self, _):
        self.closed = True
        self._invalidate(_INSTRUCTIONS)

    def choose_file(self, key):
        if self.closed:
            return
        title, suffix = _FILES[key]
        workspace = self.window.workspace
        origin = (self._stamp(), self.epoch)
        filename, _ = QFileDialog.getOpenFileName(self, f"选择{title}", str(workspace), f"{title} (*{suffix})")
        if self.closed or not filename or origin != (self._stamp(), self.epoch):
            return
        path = Path(filename)
        try:
            if path.parent != workspace:
                raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只接受当前工作区顶层的普通文件。")
            if not workspace_filename(workspace, path.name, suffix=suffix).is_file():
                raise WorkbenchError("INVALID_FILE", f"找不到指定{title}。")
        except (WorkbenchError, OSError) as error:
            self.paths[key].clear()
            self.digests[key].clear()
            self._invalidate(str(error))
            return
        if self.paths[key].text() != path.name:
            self.paths[key].setText(path.name)
            self.digests[key].clear()

    def verify_now(self):
        if not self._can_verify():
            return
        self.busy = True
        self._invalidate("正在按当前 CAD 复核两件…")
        cmd, workspace = self.window.commands, self.window.workspace
        stamp, epoch = self._stamp(), self.epoch
        names = {key: field.text() for key, field in self.paths.items()}
        digests = {key: field.text() for key, field in self.digests.items()}
        try:
            files = tuple(workspace_filename(workspace, names[key], suffix=suffix)
                          for key, (_, suffix) in _FILES.items())
            before = tuple(_file_stamp(path) for path in files)
            self.watched = frozenset(files)
            if self.watcher.addPaths([str(path) for path in files]):
                raise WorkbenchError("INVALID_FILE", "无法监视两份文件；请重新选择工作区顶层的普通文件。")
            result = cmd.verify_saved_paired_plaque_check(
                workspace=workspace, path=names["check"], expected_sha256=digests["check"],
                recipe_path=names["recipe"], expected_recipe_sha256=digests["recipe"], **cmd.guard(),
            )
            if self.closed or self.epoch != epoch:
                return
            if (self._stamp() != stamp or self.watched != frozenset(map(Path, self.watcher.files()))
                    or before != tuple(_file_stamp(path) for path in files)):
                self._invalidate(_CHANGED)
                return
        except (WorkbenchError, OSError) as error:
            if not self.closed and self.epoch == epoch:
                self._invalidate(str(error))
            return
        finally:
            self.busy = False
            if not self.closed:
                self.verify.setEnabled(self._can_verify())

        self.verified = stamp
        for index, (widget, job) in enumerate(zip(self.result_rows, result["jobs"], strict=True), 1):
            stages = "；".join(f"{_STAGES[stage['kind']]} {stage['checked_level_count']} 层" for stage in job["stages"])
            widget.setText(f"工件 {index} · {job['label']}：{stages}")
            widget.show()
        self.status.setText("两件复核通过。仅离线复核，未做实机验证。")
