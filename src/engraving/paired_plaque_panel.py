"""Desktop-only viewer for the verified two-piece offline review SVG."""

from pathlib import Path

from PySide6.QtCore import QByteArray, QFileSystemWatcher, QSignalBlocker, Qt
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from .cam_display import depth_text
from .document import WorkbenchError
from .paired_plaque_setup import SUFFIX, _filename


MENU_TITLE = "双木牌配方审图…"
_INSTRUCTIONS = "打开工作区顶层的双木牌配方，填入之前记录的可信 SHA-256，再核验。"
_STAGES = (("engraving", "刻纹"), ("profile", "孔与外形"))


def open_paired_plaque_review(window):
    dialog = window._paired_plaque_dialog
    if dialog is None:
        dialog = PairedPlaqueReviewDialog(window)
        window._paired_plaque_dialog = dialog

        def clear_reference(_):
            if window._paired_plaque_dialog is dialog:
                window._paired_plaque_dialog = None

        dialog.finished.connect(clear_reference)
        window._document_refreshed.connect(dialog.refresh_source)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def _plain(text):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


class PairedPlaqueReviewDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("pairedPlaqueReviewDialog")
        self.setWindowTitle("加工 · 双木牌配方审图")
        self.resize(780, 680)
        self.setMinimumSize(370, 310)
        self.verified = None
        self.watching = None
        self.epoch = 0
        self.closed = False
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._recipe_changed)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        self.path.setObjectName("pairedPlaqueRecipe")
        self.path.setAccessibleName("配方文件名")
        choose = QPushButton("选配方…")
        choose.setObjectName("pairedPlaqueChoose")
        choose.clicked.connect(self.choose_recipe)
        file_line = QHBoxLayout()
        file_line.addWidget(self.path, 1)
        file_line.addWidget(choose)
        form.addRow("配方文件", file_line)

        self.sha = QLineEdit()
        self.sha.setObjectName("pairedPlaqueDigest")
        self.sha.setAccessibleName("可信配方 SHA-256")
        self.sha.setPlaceholderText("填写保存配方时记录的 64 位 SHA-256")
        form.addRow("可信 SHA-256", self.sha)
        self.verify = QPushButton("核验配方")
        self.verify.setObjectName("pairedPlaqueVerify")
        self.verify.clicked.connect(self.verify_recipe)
        form.addRow(self.verify)
        self.status = _plain(_INSTRUCTIONS)
        self.status.setObjectName("pairedPlaqueStatus")
        form.addRow(self.status)

        self.names, self.levels = [], []
        for row in (1, 2):
            name = _plain(f"工件 {row} · 待核验")
            name.setObjectName(f"pairedPlaqueName{row}")
            self.names.append(name)
            form.addRow(name)
            group = {}
            for key, title in _STAGES:
                box = group[key] = QComboBox()
                box.setObjectName(f"pairedPlaque{row}_{key}")
                box.setAccessibleName(f"工件 {row} {title}深度")
                box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                box.setMinimumContentsLength(11)
                box.currentIndexChanged.connect(self._depth_changed)
                form.addRow(f"{title}深度", box)
            self.levels.append(group)
        self.render = QPushButton("生成审图")
        self.render.setObjectName("pairedPlaqueRender")
        self.render.clicked.connect(self.generate_review)
        form.addRow(self.render)
        settings = QScrollArea()
        settings.setWidgetResizable(True)
        settings.setWidget(form_host)
        self.tabs.addTab(settings, "配方与深度")

        review_host = QWidget()
        review_layout = QVBoxLayout(review_host)
        review_layout.addWidget(_plain("同尺度离线审图 · 各工件原点独立 · 不能上机"))
        view_scroll = QScrollArea()
        view_scroll.setWidgetResizable(True)
        self.view = QSvgWidget()
        self.view.setObjectName("pairedPlaqueSvg")
        self.view.setAccessibleName("两块木牌的四格离线审图")
        # Retain legibility on a small window, with scrolling instead of cutting off the sheet.
        self.view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.view.setMinimumSize(470, 430)
        view_scroll.setWidget(self.view)
        review_layout.addWidget(view_scroll, 1)
        self.tabs.addTab(review_host, "四格审图")

        self.path.textChanged.connect(self._inputs_changed)
        self.sha.textChanged.connect(self._inputs_changed)
        self.finished.connect(self._finish)
        self._invalidate(_INSTRUCTIONS)

    def _stamp(self):
        doc = self.window.commands.document
        return doc.id, doc.revision, doc.project_path

    def _clear_sheet(self):
        self.view.load(QByteArray())
        self.tabs.setCurrentIndex(0)
        self.tabs.setTabEnabled(1, False)

    def _is_watched(self, path):
        return any(Path(watched) == path for watched in self.watcher.files())

    def _stop_watching(self):
        self.watching = None
        if paths := self.watcher.files():
            self.watcher.removePaths(paths)

    def _invalidate(self, message):
        self.epoch += 1
        self.verified = None
        self._stop_watching()
        self._clear_sheet()
        self.render.setEnabled(False)
        self.verify.setEnabled(not self.closed and bool(self.path.text() and self.sha.text()))
        for row, (name, group) in enumerate(zip(self.names, self.levels, strict=True), 1):
            name.setText(f"工件 {row} · 待核验")
            for box in group.values():
                with QSignalBlocker(box):
                    box.clear()
                    box.setEnabled(False)
        self.status.setText(message)

    def _inputs_changed(self):
        self._invalidate(_INSTRUCTIONS)

    def _recipe_changed(self, path):
        # A removed watch can have a queued signal; don't invalidate a
        # reverified *different* file for an event belonging to the old one.
        if self.watching is not None and Path(path) == self.watching:
            self._invalidate("配方文件已变化，请用原来的可信摘要重新核验。")

    def refresh_source(self):
        if self.verified is not None and self.verified[0] != self._stamp():
            self._invalidate("工程或图层已变化，请重新核验配方。")

    def _finish(self, _):
        self.closed = True
        self._invalidate(_INSTRUCTIONS)

    def choose_recipe(self):
        snapshot = (self._stamp(), self.epoch)
        name, _ = QFileDialog.getOpenFileName(self, "选择双木牌配方", str(self.window.workspace),
                                              f"双木牌配方 (*{SUFFIX})")
        if self.closed or not name or snapshot != (self._stamp(), self.epoch):
            return
        path = Path(name)
        if path.parent != self.window.workspace:
            self._invalidate("只接受当前工作区顶层配方。")
            return
        self.path.setText(path.name)

    def _depth_changed(self):
        self.epoch += 1
        self._clear_sheet()
        if self.verified is not None:
            chosen = all(box.currentIndex() >= 0 for group in self.levels for box in group.values())
            self.render.setEnabled(chosen)
            self.status.setText("请点「生成审图」。" if chosen else "请给两个工件各选刻纹和孔与外形深度。")

    def verify_recipe(self):
        self._invalidate(_INSTRUCTIONS)
        cmd = self.window.commands
        stamp, epoch = self._stamp(), self.epoch
        path, digest = self.path.text(), self.sha.text()
        try:
            watched = _filename(self.window.workspace, path)
            if not watched.is_file() or not self.watcher.addPath(str(watched)):
                raise WorkbenchError("INVALID_FILE", "找不到或无法监视指定配方。")
            self.watching = watched
            report = cmd.inspect_saved_paired_plaque_setup(workspace=self.window.workspace, path=path,
                                                          expected_sha256=digest, **cmd.guard())
        except (OSError, WorkbenchError) as error:
            if not self.closed and self.epoch == epoch:
                self._invalidate(str(error))
            return
        if self.closed or self.epoch != epoch:
            return
        if self._stamp() != stamp or not self._is_watched(watched):
            self._invalidate("核验期间工程或配方已变化，请重试。")
            return
        jobs = report["preview"]["jobs"]
        self.verified = (stamp, path, digest, watched, tuple(job["label"] for job in jobs))
        for i, (job, name, group) in enumerate(zip(jobs, self.names, self.levels, strict=True), 1):
            name.setText(f"工件 {i} · {job['label']}")
            for (key, _), stage in zip(_STAGES, job["preview"]["stages"], strict=True):
                box = group[key]
                with QSignalBlocker(box):
                    for level in stage["preview"]["levels"]:
                        box.addItem(f"{depth_text(level['z_mm'])} mm")
                    # A valid first layer still needs an explicit selection.
                    box.setCurrentIndex(-1)
                    box.setPlaceholderText("请选择深度")
                    box.setEnabled(True)
        self.status.setText("两件已核验，请各选两个深度。")

    def generate_review(self):
        self._clear_sheet()
        current = self.verified
        if self.closed or current is None:
            return
        stamp, path, digest, watched, names = current
        if stamp != self._stamp() or not self._is_watched(watched):
            self._invalidate("工程或配方已变化，请重新核验。")
            return
        choices = [{"label": label, **{f"{key}_level_index": box.currentIndex() for key, box in group.items()}}
                   for label, group in zip(names, self.levels, strict=True)]
        if any(row["engraving_level_index"] < 0 or row["profile_level_index"] < 0 for row in choices):
            return
        cmd = self.window.commands
        epoch = self.epoch
        try:
            result = cmd.render_paired_plaque_setup_review(workspace=self.window.workspace, path=path,
                                                            expected_sha256=digest, selections=choices, **cmd.guard())
        except WorkbenchError as error:
            if not self.closed and self.epoch == epoch:
                self._invalidate(str(error))
            return
        if self.closed or self.epoch != epoch:
            return
        if self._stamp() != stamp or not self._is_watched(watched):
            self._invalidate("生成期间工程或配方已变化，请重新核验。")
            return
        # The SVG is produced by the internal bounded renderer, never loaded
        # from a user-supplied URL or handed to a web view.
        self.view.load(QByteArray(result["svg"].encode("utf-8")))
        renderer = self.view.renderer()
        if not renderer.isValid():
            self._invalidate("桌面未能显示审图，未保留部分结果。")
            return
        renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.status.setText("两件四格已生成；仅供离线审图。")
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)
