"""Desktop create, revise and accept a native text proposal; never flatten it to curves."""
from __future__ import annotations

import json
import unicodedata

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QComboBox, QLabel, QPlainTextEdit, QScrollArea

from .document import WorkbenchError


def _plain(value):
    # A retained format control can affect shaping. Do not let it reorder the
    # literal review fields, or mutate the stored text to make the review safe.
    return "".join(f"[U+{ord(c):04X}]" if unicodedata.category(c) == "Cf" else c for c in value)


def _summary(report):
    fields = report["parameters"]
    lines = [
        "目标：" + ("编辑 " + "、".join(report["entity_ids"]) if report["entity_ids"] else "新建文字对象"),
        "写入图层：" + str(report["preview"][0]["layer"]),
        "内容：" + _plain(fields["text"]),
        f"首字格左上角 (mm)：{fields['anchor_mm']}",
        "排列：" + ("横向，换行向下" if fields["direction"] == "horizontal" else "纵向，换列向左"),
        f"字高 / 附加字距 / 附加行列距 (mm)：{fields['height_mm']} / "
        f"{fields['letter_spacing_mm']} / {fields['line_spacing_mm']}",
        f"请求字体：{fields['font_family']}；明确指定的替代字体：{fields['fallback_family'] or '无'}",
        "本机字形与排版核对（不证明字体授权或可加工）：",
        _plain(json.dumps(report["text_review"], ensure_ascii=False, indent=2)),
    ]
    return "\n".join(lines)


def _catalog_family(form, label, name, initial, families):
    # A missing family's name survives editing. Merely opening this form must
    # not adopt Qt's default or replace an unavailable font with a local face.
    field = QComboBox()
    field.setEditable(True)
    field.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    field.addItem("")
    field.addItems(families)
    field.setCurrentText(initial or "")
    field.setObjectName(name)
    field.setAccessibleName(label)
    form.addRow(label, field)
    return field


def open_text(editor, mode):
    window, commands = editor.window, editor.commands
    document = commands.document
    stamp, epoch = window._context_stamp(), document.selection_epoch
    ids = list(document.selection)
    attached = None
    current = None
    if mode == "external":
        try:
            attached = commands.review_editable_text_preview()
        except WorkbenchError as error:
            window.status.setText(str(error))
            return
    elif mode == "edit":
        if len(ids) != 1:
            window.status.setText("请在画布选中一个可编辑文字对象。")
            return
        current = commands.get_entity(document.id, ids[0])
        if current["type"] not in ("EDITABLE_TEXT", "PATH_TEXT"):
            window.status.setText("选中项不是可编辑文字；不能从字形轮廓反推原文。")
            return
    elif mode == "create":
        if ids:
            window.status.setText("请先清空选区再新建文字；编辑已有文字请使用“编辑选中文字”。")
            return
    else:
        raise ValueError("未识别的文字编辑入口。")

    def setup(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setMinimumWidth(430)
        title = QLabel()
        title.setWordWrap(True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow(title)
        if attached is None:
            title.setText(("保留对象 ID、图层与原文：" + ids[0] if current else
                           "先在画布拾取首字格左上角，再输入文字。") +
                          "\n只保存排版与字体名称，不嵌入字体，也不产生加工轮廓。")
            anchor_title = ("解除关联后使用的源锚点" if current and current["type"] == "PATH_TEXT" else "首字格左上角")
            if current and current["type"] == "PATH_TEXT":
                title.setText(title.text() + "\n本项编辑保留沿线关联；排版位置由基线决定，源锚点仅在解除关联后使用。")
            anchor = editor._point(dialog, form, guard, anchor_title,
                                   initial=current["anchor_mm"] if current else ("", ""))
            content = QPlainTextEdit()
            content.setObjectName("editableTextContent")
            content.setAccessibleName("可编辑文字内容")
            content.setTabChangesFocus(True)
            content.setMaximumHeight(85)
            if current:
                content.setPlainText(current["text"])
            form.addRow("文字内容（可换行）", content)
            families = QFontDatabase.families()
            family = _catalog_family(form, "请求字体族", "editableTextFamily",
                                     current["font_family"] if current else "", families)
            fallback = _catalog_family(form, "允许的替代字体（可留空）", "editableTextFallback",
                                       current["fallback_family"] if current else "", families)
            direction = editor._choice(form, "排列方向", (("横排，换行向下", "horizontal"), ("竖排，换列向左", "vertical")))
            direction.setObjectName("editableTextDirection")
            if current:
                direction.setCurrentIndex(direction.findData(current["direction"]))
            metrics = {}
            for key, label, default in (("height_mm", "字高 (mm)", 10),
                                        ("letter_spacing_mm", "附加字距 (mm)", 0),
                                        ("line_spacing_mm", "附加行 / 列距 (mm)", 0)):
                field = editor._line(form, label, current[key] if current else default)
                field.setObjectName(key)
                metrics[key] = field

            def request():
                return dict(anchor_mm=list(anchor()), text=content.toPlainText(),
                            font_family=family.currentText(), fallback_family=fallback.currentText() or None,
                            direction=direction.currentData(), **{k: float(v.text()) for k, v in metrics.items()})
        else:
            title.setText("接回外部文字提案。下方显示的是尚未写入的内容；请先点预览核对，再明确确定或取消。")

        details = QLabel()
        details.setObjectName("editableTextReview")
        details.setWordWrap(True)
        details.setTextFormat(Qt.TextFormat.PlainText)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if attached is not None:
            details.setText(_summary(attached))
        box = QScrollArea()
        box.setWidgetResizable(True)
        box.setWidget(details)
        box.setMinimumHeight(100)
        box.setMaximumHeight(170)
        form.addRow(box)
        form.setRowVisible(box, attached is not None)

        token = None

        def clear():
            nonlocal token
            if token is not None and attached is None:
                commands._drop_editable_text(token)
            token = None
            if attached is None:
                details.clear()
                form.setRowVisible(box, False)

        def act(preview):
            nonlocal token
            if not preview:
                return commands._confirm_editable_text(token)
            if attached is not None:
                report = commands.review_editable_text_preview()
                if report["text_preview_id"] != attached["text_preview_id"]:
                    raise WorkbenchError("STALE_PREVIEW", "外部提案已替换，请关闭并重新接回。")
            else:
                layer = {"layer": window.active_layer()} if current is None else {}
                report = commands.preview_editable_text(ids, request(), epoch, **guard, **layer)
            token = report["text_preview_id"]
            details.setText(_summary(report))
            form.setRowVisible(box, True)
            return {**report, "preview_status": "文字预览，尚未写入；确认后仍可编辑原文。"}

        act.clear = clear
        if attached is not None:
            # Opening A then receiving B must never cancel/accept B by closing A.
            dialog.finished.connect(lambda *_: commands._drop_editable_text(attached["text_preview_id"]))
        else:
            dialog.finished.connect(lambda *_: clear())
        return act

    titles = {"create": "新建可编辑文字", "edit": "编辑选中文字", "external": "接回外部文字提案"}
    editor._show(titles[mode], setup, preview=True, preview_required=True, expected_context=stamp)
