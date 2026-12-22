"""Passive, project-only view of current JDP import instance members."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from .document import WorkbenchError

MENU_TITLE = "核对工程中的 JDP 来源…"
PAGE = 20
HISTORY_NOTE = ("原 JDP 文件身份、严格或仅设计导入方式、最初对象数、当时未导入的浮雕和已有路径数："
                "该来源记录未记录。未记录不等于 0。")


def open_jdp_project_sources(window):
    commands = window.commands
    document = commands.document
    drawing = document.drawing
    guard = commands.guard()
    dialog = QDialog(window, objectName="projectJdpSourcesDialog")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.setWindowTitle("核对工程中的 JDP 来源")
    dialog.resize(710, 500)
    layout = QVBoxLayout(dialog)
    note = QLabel("只看工程保存的导入实例和当前成员；不会打开原 JDP 文件。")
    note.setWordWrap(True)
    layout.addWidget(note)
    chooser = QComboBox(objectName="projectJdpSourceChoice")
    chooser.setPlaceholderText("请选择一个导入实例")
    layout.addWidget(chooser)

    def navigation(kind, caption):
        bar = QHBoxLayout()
        layout.addLayout(bar)
        previous = QPushButton(f"上一页{caption}", objectName="projectJdpPrevious" + kind)
        following = QPushButton(f"下一页{caption}", objectName="projectJdpNext" + kind)
        bar.addWidget(previous)
        bar.addWidget(following)
        return previous, following

    sprev, snext = navigation("Sources", "来源")
    report = QPlainTextEdit(objectName="projectJdpSourceReport")
    report.setReadOnly(True)
    layout.addWidget(report)
    mprev, mnext = navigation("Members", "成员")
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    source_offset = member_offset = 0
    expired = False

    def expire(message):
        nonlocal expired
        expired = True
        with QSignalBlocker(chooser):
            chooser.clear()
        for widget in (chooser, sprev, snext, mprev, mnext):
            widget.setEnabled(False)
        report.setPlainText(message)

    def current():
        if not expired and (commands.document is not document or document.drawing is not drawing
                            or document.revision != guard["expected_revision"]):
            expire("工程或版本已变化。请关闭后重新核对。")
        return not expired

    def read(source_id, offset):
        if current():
            try:
                page = commands.inspect_project_jdp_sources(**guard, source_id=source_id, offset=offset, limit=PAGE)
            except WorkbenchError as error:
                expire(str(error))
            else:
                if current():
                    return page
        return None

    def sources(offset):
        nonlocal source_offset, member_offset
        page = read(None, offset)
        if page is None:
            return
        source_offset, member_offset = offset, 0
        with QSignalBlocker(chooser):
            chooser.clear()
            for row in page["sources"]:
                key = row["source_id"]
                chooser.addItem(f"{key} · {row['current_member_count']} 个当前成员", key)
            chooser.setCurrentIndex(-1)
        chooser.setEnabled(bool(page["sources"]))
        sprev.setEnabled(offset > 0)
        snext.setEnabled(page["next_offset"] is not None)
        mprev.setEnabled(False)
        mnext.setEnabled(False)
        text = (f"工程中记录了 {page['total']} 个 JDP 导入实例。请选择要核对的一项。" if page["total"]
                else "工程中没有明确标为 JDP 的来源记录，不能据此断言没有导入过 JDP。")
        report.setPlainText(text + "\n" + HISTORY_NOTE)

    def members(offset):
        nonlocal member_offset
        source_id = chooser.currentData()
        if source_id is None:
            return
        page = read(source_id, offset)
        if page is None:
            return
        member_offset = offset
        source = page["source"]
        rows = [f"工程导入实例：{source_id}（不是原文件身份）",
                f"来源单位：{source['source_unit']}；当前保留成员：{page['total']}",
                HISTORY_NOTE, "以下是当前实体、图层和直接组，不是导入时的历史快照。", ""]
        for n, row in enumerate(page["members"], offset + 1):
            group = row["current_direct_group"]
            group_label = (f"{group['name']} [{group['id']}]；父组 ID：{group['parent_id'] or '无'}"
                           if group else "无")
            rows.append(f"{n}. {row['entity_id']} · {row['type']} · {row['layer']} · 当前直接组：{group_label}")
        report.setPlainText("\n".join(rows))
        mprev.setEnabled(offset > 0)
        mnext.setEnabled(page["next_offset"] is not None)

    chooser.currentIndexChanged.connect(lambda _: members(0))
    sprev.clicked.connect(lambda: sources(max(0, source_offset - PAGE)))
    snext.clicked.connect(lambda: sources(source_offset + PAGE))
    mprev.clicked.connect(lambda: members(max(0, member_offset - PAGE)))
    mnext.clicked.connect(lambda: members(member_offset + PAGE))
    window._document_refreshed.connect(current)
    dialog.finished.connect(lambda _: window._document_refreshed.disconnect(current))
    sources(0)
    dialog.open()
