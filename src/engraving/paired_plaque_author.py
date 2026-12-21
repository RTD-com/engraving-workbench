"""Create a dual-plaque offline recipe through the desktop CAM menu."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from .cam_display import depth_text
from .capsule_layer_batch import CAPSULE_BATCH_LABEL_LIMIT
from .document import WorkbenchError
from .paired_plaque_setup import SUFFIX, normalize_jobs, project_locator


MENU_TITLE = "新建双木牌配方…"
_READY = "两件用各自的图层、坐标和参数。先预检，再另存离线配方。"
_ROLES = (("outline", "外框"), ("holes", "圆孔"), ("line", "直刻线"), ("arc", "半圆刻纹"))
_VECTORS = (("work_origin_mm", "工件原点 X,Y", 2), ("stock_bounds_mm", "工件毛坯 左,下,右,上", 4))
_SCALARS = (
    ("safety_z_mm", "安全 Z"), ("minimum_wall_mm", "最小孔壁"),
    ("minimum_mark_clearance_mm", "刻纹最小净距"), ("minimum_between_marks_mm", "两刻纹最小净距"),
)
_STAGES = (("engraving", "刻纹"), ("profile", "孔与外形"))
_PARAMETERS = (("tool_diameter_mm", "刀径"), ("depth_mm", "终深"), ("max_stepdown_mm", "单层上限"))


def _plain(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def open_paired_plaque_author(window):
    dialog = window._paired_plaque_author
    if dialog is None:
        dialog = PairedPlaqueAuthorDialog(window)
        window._paired_plaque_author = dialog

        def detach(_):
            if window._paired_plaque_author is dialog:
                window._paired_plaque_author = None

        dialog.finished.connect(detach)
        window._document_refreshed.connect(dialog.refresh_source)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def _number_list(text, count):
    fields = text.replace("，", ",").split(",")
    if len(fields) != count:
        raise ValueError
    values = [float(field.strip()) for field in fields]
    return values if count > 1 else values[0]


class _JobForm(QScrollArea):
    def __init__(self, index, changed):
        super().__init__()
        self.index = index
        self.setWidgetResizable(True)
        panel = QWidget()
        form = QFormLayout(panel)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.setWidget(panel)
        self.entries, self.roles = {}, {}
        self._field(form, "label", "工件名称", changed, limit=CAPSULE_BATCH_LABEL_LIMIT)
        for key, role in _ROLES:
            box = self.roles[key] = QComboBox()
            box.setObjectName(f"pairedAuthor{index}_{key}")
            box.setAccessibleName(f"工件 {index} {role}图层")
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            box.currentIndexChanged.connect(changed)
            form.addRow(f"{role}图层", box)
        for key, title, _ in _VECTORS:
            self._field(form, key, title + " (mm)", changed)
        for key, title in _SCALARS:
            self._field(form, key, title + " (mm)", changed)
        for stage, label in _STAGES:
            form.addRow(_plain(label))
            for key, title in _PARAMETERS:
                self._field(form, f"{stage}_{key}", f"{label}{title} (mm)", changed)

    def _field(self, form, key, title, changed, *, limit=120):
        edit = self.entries[key] = QLineEdit()
        edit.setObjectName(f"pairedAuthor{self.index}_{key}")
        edit.setAccessibleName(f"工件 {self.index} {title}")
        edit.setMaxLength(limit)
        edit.setMinimumWidth(130)
        edit.textChanged.connect(changed)
        form.addRow(title, edit)

    def set_layers(self, layers, same_document):
        for box in self.roles.values():
            chosen = box.currentData() if same_document else None
            with QSignalBlocker(box):
                box.clear()
                box.addItem("请选择可见图层")
                for name in layers:
                    box.addItem(name, name)
                    box.setItemData(box.count()-1, name, Qt.ItemDataRole.ToolTipRole)
                i = box.findData(chosen) if chosen is not None else -1
                box.setCurrentIndex(max(0, i))

    def complete(self):
        return all(entry.text().strip() for entry in self.entries.values()) and all(
            box.currentData() is not None for box in self.roles.values()
        )

    def settings(self):
        row = {"label": self.entries["label"].text().strip(),
               "role_layers": {key: box.currentData() for key, box in self.roles.items()}}

        def parse(key, count):
            try:
                return _number_list(self.entries[key].text(), count)
            except (ValueError, OverflowError) as error:
                title = self.entries[key].accessibleName()
                raise WorkbenchError("INVALID_ARGUMENT", f"{title}需要 {count} 个有效毫米数值。") from error

        for key, _, count in _VECTORS:
            row[key] = parse(key, count)
        for key, _ in _SCALARS:
            row[key] = parse(key, 1)
        for stage, _ in _STAGES:
            row[stage] = {key: parse(f"{stage}_{key}", 1) for key, _ in _PARAMETERS}
        return row


def _summaries(preview):
    def depths(levels):
        values = [depth_text(level["z_mm"]) for level in levels]
        return ("/".join(values) if len(values) <= 5 else f"{values[0]} 至 {values[-1]}（{len(values)} 层）")

    lines = []
    for i, job in enumerate(preview["jobs"], 1):
        piece = job["preview"]
        origin = ", ".join(f"{coord:g}" for coord in piece["work_origin_mm"])
        marks, profile = [depths(stage["preview"]["levels"]) for stage in piece["stages"]]
        lines.append(f"{i} · {job['label']} | 原点 ({origin}) mm\n刻纹 {marks} mm，孔与外形 {profile} mm")
    return "\n".join(lines)


class PairedPlaqueAuthorDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("加工 · 新建双木牌配方")
        self.setObjectName("pairedPlaqueAuthorDialog")
        self.resize(630, 690)
        self.setMinimumSize(370, 360)
        self.pending = None
        self.epoch = 0
        self.closed = False
        self.saving = False
        self.source = None
        self.visible = ()
        layout = QVBoxLayout(self)
        layout.addWidget(_plain(_READY))
        self.tabs = QTabWidget()
        self.forms = [_JobForm(i, self._form_changed) for i in (1, 2)]
        for i, form in enumerate(self.forms, 1):
            self.tabs.addTab(form, f"工件 {i}")
        layout.addWidget(self.tabs, 1)

        steps = QHBoxLayout()
        self.run = QPushButton("预检两件")
        self.run.setObjectName("pairedAuthorPreflight")
        self.run.clicked.connect(self.preflight)
        self.save = QPushButton("另存配方…")
        self.save.setObjectName("pairedAuthorSave")
        self.save.clicked.connect(self.save_recipe)
        steps.addWidget(self.run)
        steps.addWidget(self.save)
        layout.addLayout(steps)
        self.summary = _plain("")
        self.summary.setObjectName("pairedAuthorSummary")
        layout.addWidget(self.summary)
        self.status = _plain(_READY)
        self.status.setObjectName("pairedAuthorStatus")
        layout.addWidget(self.status)
        receipt = QHBoxLayout()
        self.digest = QLineEdit()
        self.digest.setReadOnly(True)
        self.digest.setObjectName("pairedAuthorDigest")
        self.digest.setAccessibleName("已保存配方的 SHA-256")
        self.digest.setPlaceholderText("成功另存后显示 SHA-256")
        self.copy_digest = QPushButton("复制 SHA-256")
        self.copy_digest.setObjectName("pairedAuthorCopy")
        self.copy_digest.clicked.connect(self._copy)
        receipt.addWidget(self.digest, 1)
        receipt.addWidget(self.copy_digest)
        layout.addLayout(receipt)
        self.finished.connect(self._finish)
        self.refresh_source()

    def _stamp(self):
        doc = self.window.commands.document
        return doc.id, doc.revision, doc.project_path, doc.dirty

    def _buttons(self):
        live = not self.saving and not self.closed
        self.run.setEnabled(live and all(form.complete() for form in self.forms))
        self.save.setEnabled(live and self.pending is not None and self.pending[3])
        self.copy_digest.setEnabled(live and bool(self.digest.text()))

    def _invalidate(self, message):
        self.epoch += 1
        self.pending = None
        self.summary.clear()
        self.digest.clear()
        self.status.setText(message)
        self._buttons()

    def _form_changed(self):
        self._invalidate("设置已变化，请重新预检两件。")

    def refresh_source(self):
        stamp = self._stamp()
        if stamp == self.source or self.closed:
            return
        doc = self.window.commands.document
        same_document = self.source is not None and self.source[0] == stamp[0]
        names = tuple(sorted((layer.name for layer in doc.drawing.layers if layer.visible), key=str.casefold))
        if not same_document or names != self.visible:
            for form in self.forms:
                form.set_layers(names, same_document)
        self.source, self.visible = stamp, names
        self._invalidate("工程或图层已变化，请重新预检。" if same_document else _READY)

    def _finish(self, _):
        self.closed = True
        self._invalidate(_READY)

    def _copy(self):
        if self.digest.text():
            QGuiApplication.clipboard().setText(self.digest.text())
            self.status.setText("SHA-256 已复制，可粘贴到「双木牌配方审图」。")

    def _can_save_source(self):
        doc = self.window.commands.document
        try:
            project_locator(self.window.workspace, doc)
            return not doc.dirty and doc.project_path.is_file()
        except (OSError, WorkbenchError):
            return False

    def preflight(self):
        if self.closed or self.saving or not all(form.complete() for form in self.forms):
            return
        self._invalidate("正在预检。")
        cmd = self.window.commands
        stamp, epoch = self._stamp(), self.epoch
        try:
            jobs = normalize_jobs([form.settings() for form in self.forms])
            result = cmd.preview_capsule_plate_batch_by_role_layers(jobs=jobs, **cmd.guard())
        except WorkbenchError as error:
            if not self.closed and self.epoch == epoch:
                self._invalidate(str(error))
            return
        if self.closed or self.epoch != epoch or self._stamp() != stamp:
            return
        enabled = self._can_save_source()
        self.pending = (stamp, epoch, jobs, enabled)
        self.summary.setText(_summaries(result))
        self.status.setText("两件均通过预检，可另存离线配方。" if enabled else
                            "两件均通过。请先在此工作区保存原生 CAD 工程，再重新预检。")
        self._buttons()

    def save_recipe(self):
        pending = self.pending
        if self.closed or self.saving or pending is None or not pending[3]:
            return
        stamp, epoch, jobs, _ = pending
        self.saving = True
        self._buttons()
        try:
            filename, _ = QFileDialog.getSaveFileName(
                self, "另存双木牌配方", str(self.window.workspace / f"paired{SUFFIX}"),
                f"双木牌配方 (*{SUFFIX})", options=QFileDialog.Option.DontConfirmOverwrite,
            )
            if self.closed:
                return
            if self.epoch != epoch or self.pending is not pending or self._stamp() != stamp:
                self._invalidate("选择文件期间设置或工程已变化，请重新预检；未写入。")
                return
            if not filename:
                self._invalidate("已取消另存。再次另存前请重新预检。")
                return
            path = Path(filename)
            if path.parent != self.window.workspace:
                self._invalidate("只接受当前工作区顶层文件名；未写入。")
                return
            if not self._can_save_source():
                self._invalidate("原 CAD 工程尚未保存在此工作区；未写入。")
                return
            try:
                cmd = self.window.commands
                receipt = cmd.save_paired_plaque_setup(workspace=self.window.workspace, output_path=path.name,
                                                      jobs=jobs, **cmd.guard())
            except WorkbenchError as error:
                self._invalidate(str(error))
                return
            self.pending = None
            self.digest.setText(receipt["recipe_sha256"])
            self.status.setText(f"已另存 {receipt['filename']}。请保留这串 SHA-256；未写图纸或工序。")
        finally:
            self.saving = False
            if not self.closed:
                self._buttons()
