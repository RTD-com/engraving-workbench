"""User-owned design motifs, literal text batches and a read-only paper proof."""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QTextBrowser, QWidget,
)

from .canvas import Canvas
from .command_catalog import tag_entry
from .document import WorkbenchError
from .editable_text import EditableText
from .geometry import geometry_type


_TITLES = {
    "capture": "从选区建模板", "insert": "插入模板", "serial": "按变量批量插入",
    "import": "从文件读入模板", "export": "另存模板文件", "replace": "替换选中文字",
    "number_selection": "为选中文字编号", "external": "接回外部图库或文字提案", "paper": "纸面打印预览",
}
_NEEDS_TEXT = {"number_selection", "replace"}
_FROM_SHELF = {"insert", "serial", "export"}


def setup_menus(editor, file_menu, edit_menu):
    gallery = file_menu.addMenu("用户图库")
    text_menu = edit_menu.addMenu("批量文字")
    for menu, mode, key in (
        (gallery, "capture", "file.artwork.capture"), (gallery, "insert", "file.artwork.insert"),
        (gallery, "serial", "file.artwork.serial"), (gallery, "import", "file.artwork.import"),
        (gallery, "export", "file.artwork.export"), (file_menu, "paper", "file.paper.preview"),
        (text_menu, "number_selection", "edit.artwork.number_selection"), (text_menu, "replace", "edit.artwork.replace"),
        (text_menu, "external", "edit.artwork.review"),
    ):
        editor.window._action(menu, _TITLES[mode] + "…",
                              tag_entry(key, lambda mode=mode: open_form(editor, mode)))


def _named(widget, name):
    widget.setObjectName("artwork" + name)
    return widget


def _label(text):
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setWordWrap(True)
    return widget


def _plain(text):
    # Literal user strings must not silently reorder the review or become markup.
    return "".join(f"[U+{ord(c):04X}]" if unicodedata.category(c) == "Cf" else c for c in text)


def _details(form):
    box = QTextBrowser(objectName="artworkReport")
    box.setOpenLinks(False)
    box.setOpenExternalLinks(False)
    box.setAccessibleName("逐项复核内容")
    box.setMinimumHeight(74)
    box.setMaximumHeight(142)
    form.addRow(box)
    return box


def _pair(form, label, suffix, values):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    fields = []
    for key, value in values:
        layout.addWidget(_label(key))
        item = QLineEdit(str(value))
        item.setAccessibleName(f"{label} {key}")
        _named(item, suffix + key)
        layout.addWidget(item)
        fields.append(item)
    form.addRow(label, row)
    return lambda: [float(f.text()) for f in fields]


def _batch_fields(editor, form, selected_count=None):
    options = (("自动计算流水号", "sequence"), ("输入逐行变量表", "rows"))
    source = _named(editor._choice(form, "变量来源", options), "RowSource")
    variable = _named(editor._line(form, "变量名", "no"), "Variable")
    numeric = QWidget()
    layout = QHBoxLayout(numeric)
    layout.setContentsMargins(0, 0, 0, 0)
    nums = []
    for title, suffix, default in (("起始", "Start", "1"), ("步长", "Increment", "1"),
                                   ("位数", "Digits", "3"), ("条数", "Count", str(selected_count or 1))):
        layout.addWidget(_label(title))
        field = _named(QLineEdit(default), suffix)
        field.setAccessibleName(title)
        field.setMaximumWidth(72)
        if suffix == "Count" and selected_count is not None:
            field.setReadOnly(True)
        layout.addWidget(field)
        nums.append(field)
    form.addRow("流水号", numeric)
    table = QPlainTextEdit(objectName="artworkRows")
    table.setTabChangesFocus(False)
    table.setMaximumHeight(85)
    table.setAccessibleName("变量表，首行为列名，以制表符分列")
    table.setPlaceholderText("no\tname\n007\t木牌\n008\t花窗")
    form.addRow("变量表（首行列名）", table)
    hint = _label("表格可从电子表格粘贴：按行对应副本或所选文字，制表符分列。空格、前导零按原样保留。")
    form.addRow(hint)

    def show_fields(*_):
        sequence = source.currentData() == "sequence"
        for field in (variable, numeric):
            form.setRowVisible(field, sequence)
        for field in (table, hint):
            form.setRowVisible(field, not sequence)
    source.currentIndexChanged.connect(show_fields)
    show_fields()

    def read():
        if source.currentData() == "sequence":
            try:
                start, inc, width, count = (int(f.text()) for f in nums)
            except ValueError as error:
                raise ValueError("流水号的起始、步长、位数和条数都必须为整数。") from error
            return {"sequence": dict(variable=variable.text(), start=start, increment=inc, count=count, width=width)}
        value = table.toPlainText()
        if len(value) > 262144:
            raise ValueError("输入表过大，请分批处理。")
        lines = value.split("\n")
        if lines[-1] == "":
            lines.pop()
        if len(lines) < 2:
            raise ValueError("需要一行变量名以及至少一行值。")
        names = lines.pop(0).split("\t")
        if not all(names) or len(names) != len(set(names)):
            raise ValueError("变量名不可为空或重复。")
        rows = []
        for n, line in enumerate(lines, 2):
            cells = line.split("\t")
            if len(cells) != len(names):
                raise ValueError(f"变量表第 {n} 行的列数与表头不同。")
            rows.append(dict(zip(names, cells)))
        return {"rows": rows}
    return read


def _file_choice(editor, dialog, form, save):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    path = QLineEdit(objectName="artworkFilePath")
    path.setReadOnly(True)
    path.setAccessibleName("本地模板文件")
    button = QPushButton("选择另存位置…" if save else "选择模板文件…")
    button.setAutoDefault(False)
    layout.addWidget(path)
    layout.addWidget(button)
    form.addRow("本地文件", row)

    def browse():
        window = editor.window
        if not window._form_is_current(dialog):
            return
        title = "另存独立模板文件（不覆盖已有文件）" if save else "读取独立设计模板文件"
        pattern = "独立设计工程 (*.cad.json)"
        if save:
            filename, _ = QFileDialog.getSaveFileName(dialog, title,
                str(Path(window.workspace) / "模板.motif.cad.json"), pattern)
        else:
            filename, _ = QFileDialog.getOpenFileName(dialog, title, str(window.workspace), pattern)
        if filename and window._form_is_current(dialog):
            path.setText(filename)
    button.clicked.connect(browse)

    def get():
        if not path.text():
            raise ValueError("请先选择一个 .cad.json 文件。")
        return path.text()
    return get


def _summary(report, original, stage):
    mode = report["action"]
    rows = [_TITLES.get(mode, mode) + " · 尚未提交"]
    if mode in ("capture", "import"):
        rows.append("只建立独立图库项；不会写回来源工程。小图显示以插入点为原点的模板。")
    elif mode in ("insert", "serial"):
        rows.append("插入独立副本，不会更改原模板。位置、平移距离以工程毫米计。")
    else:
        rows.append("只改下列文字的内容，依当前有序选区逐项对应。")
    review = report["review"]
    labels = {"entity_count": "模板对象数", "copies": "副本数", "added_count": "新增对象数",
              "changed_count": "改动文字数", "row_count": "目标文字数", "match_count": "匹配数",
              "new_layers": "新建图层", "layer_names": "模板图层"}
    rows.append("；".join(label + "：" + str(review[key]) for key, label in labels.items() if key in review))
    params = report["parameters"]
    if "name" in params:
        rows.append("图库项：" + params["name"])
    if "position_mm" in params:
        rows.append("首个插入基点 (mm)：" + str(params["position_mm"]))
    evidence = {item["entity_id"]: item["display"] for item in review.get("font_evidence", ())}
    source_by_id = {e.id: e for e in original.entities} if mode in _NEEDS_TEXT else {}
    by_id = {e.id: e for e in stage.entities}
    for i, key in enumerate(report["result_ids"], 1):
        entity = by_id[key]
        row = f"{i}. {key} · {entity.layer} · {geometry_type(entity.geometry)}"
        if isinstance(entity.geometry, EditableText):
            old = source_by_id.get(key)
            before = ((json.dumps(old.geometry.text, ensure_ascii=False) + " → ")
                      if old is not None and isinstance(old.geometry, EditableText) else "")
            row += "：" + before + json.dumps(entity.geometry.text, ensure_ascii=False)
            row += f"；首字格 {entity.geometry.anchor_mm} mm；字体 {entity.geometry.font_family}"
            if key in evidence:
                row += "；" + evidence[key]["message"]
        rows.append(row)
    rows.extend(("完整输入：" + json.dumps(params, ensure_ascii=False),
                 "小图为缩放预览。未嵌入字体，不证明字体或图案授权，不生成加工数据。"))
    return _plain("\n".join(rows))


def open_form(editor, mode):
    window, commands = editor.window, editor.commands
    doc = commands.document
    ids, epoch, stamp = list(doc.selection), doc.selection_epoch, window._context_stamp()
    if mode == "paper":
        return _paper_form(editor, ids, epoch, stamp)
    if mode in _NEEDS_TEXT or mode == "capture":
        if not ids:
            window.status.setText("请先在画布选中要处理的对象。")
            return
        if mode in _NEEDS_TEXT:
            by_id = {e.id: e for e in doc.drawing.entities}
            if any(k not in by_id or type(by_id[k].geometry) is not EditableText for k in ids):
                window.status.setText("请只选独立的可编辑文字；轮廓和沿线文字不能直接参与本次替换。")
                return
    elif mode in {"insert", "serial"} and ids:
        window.status.setText("请先清空选区再插入图库副本，以免把已有对象误作替换目标。")
        return
    attached = None
    entries = []
    try:
        if mode in _FROM_SHELF:
            entries = commands.list_artwork_library(**commands.guard())["entries"]
            if not entries:
                window.status.setText("当前图库为空。请先从选区建模板，或从本地模板文件读入。")
                return
        elif mode == "external":
            attached = commands.review_artwork_library_preview()
            if attached["action"] not in {"capture", "insert", "serial", "import", "replace", "number_selection"} or attached["entity_ids"] != ids:
                raise WorkbenchError("STALE_PREVIEW", "提案目标与当前选区不符，请重新发起提案。")
    except WorkbenchError as error:
        window.status.setText(str(error))
        return
    if mode == "export":
        return _export_form(editor, entries, stamp)

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setMinimumWidth(480)
        notice = {
            "capture": "将选区作为独立模板保存在本次会话的用户图库；用“另存模板文件”可跨会话复用。",
            "import": "只读显式选择的设计工程，以文件原点为插入基点。预览后确定才加入会话图库，不打开或替换当前工程。",
            "insert": "按模板原尺寸插入独立副本，使用保存的图层；以后修改模板不改变已有图纸。",
            "serial": "依输入行顺序在首个插入位置及其逐次平移处生成副本。模板文字中的 ${no} 等标记按字面变量替换。",
            "number_selection": "依当前选区顺序逐项生成文字。例：模板“木牌-${no}”，起始 8、位数 3 得“木牌-008”。",
            "replace": "区分大小写，只在当前选中的独立文字中作字面替换。不使用正则，不自动扩展到全图。",
            "external": "这是既有提案。先点预览逐项复核，再由本机操作者明确确定或取消。",
        }[mode]
        form.addRow(_label(notice))
        if ids and mode in _NEEDS_TEXT | {"capture"}:
            scope = QTextBrowser()
            scope.setOpenLinks(False)
            scope.setMaximumHeight(50)
            scope.setAccessibleName("选区顺序")
            scope.setPlainText("选区顺序：" + " → ".join(ids))
            form.addRow(scope)
        if mode in ("capture", "import"):
            name = _named(editor._line(form, "图库项名称"), "Name")
        elif mode in _FROM_SHELF:
            name = _named(editor._choice(form, "选择图库项", [(e["name"], e["name"]) for e in entries]), "Entry")
        if mode in ("capture", "insert", "serial"):
            point = editor._point(dialog, form, guard, "模板基点" if mode == "capture" else "插入位置",
                                  initial=("", ""))
        if mode == "import":
            path = _file_choice(editor, dialog, form, False)
        if mode == "serial":
            arrangement = _named(editor._choice(form, "副本排列", (("逐个平移", "linear"),
                ("横排优先，满列换行", "row_major"), ("竖排优先，满行换列", "column_major"))), "Arrangement")
            step = _pair(form, "基点间距 X / Y (mm)", "Step", (("X", ""), ("Y", "")))
            span = _named(editor._integer(form, "每行列数 / 每列行数", 2, 1, 64), "GridSpan")
            arrangement.currentIndexChanged.connect(lambda *_: form.setRowVisible(span, arrangement.currentData() != "linear"))
            form.setRowVisible(span, False)
        if mode == "number_selection":
            template = _named(editor._line(form, "文字模板", "${no}"), "Template")
        if mode in ("serial", "number_selection"):
            batch = _batch_fields(editor, form, len(ids) if mode == "number_selection" else None)
        if mode == "replace":
            find = _named(editor._line(form, "查找文字"), "Find")
            repl = _named(editor._line(form, "替换为（可留空）"), "Replacement")

        def parameters():
            if mode == "capture":
                return dict(name=name.text(), origin_mm=list(point()))
            if mode == "insert":
                return dict(name=name.currentData(), position_mm=list(point()))
            if mode == "serial":
                order = arrangement.currentData()
                spacing = {"step_mm": step()} if order == "linear" else {
                    "grid": dict(order=order, span=span.value(), pitch_mm=step())}
                return dict(name=name.currentData(), position_mm=list(point()), **spacing, **batch())
            if mode == "replace":
                return dict(find=find.text(), replacement=repl.text())
            if mode == "number_selection":
                return dict(template_text=template.text(), **batch())
            raise ValueError("该模式没有可修改的提案参数。")

        details = _details(form)
        proof = Canvas()
        proof.setObjectName("artworkProof")
        proof.setAccessibleName("未提交的模板或工程设计预览")
        proof.setInteractive(False)
        proof.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        proof.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        proof.setMinimumHeight(100)
        proof.setMaximumHeight(175)
        form.addRow(proof)
        form.setRowVisible(proof, False)
        attached_id = attached["artwork_preview_id"] if attached else None
        token = None

        def clear():
            nonlocal token
            if token is not None and attached_id is None:
                commands._drop_artwork_library(token)
            token = None
            details.clear()
            form.setRowVisible(proof, False)

        def handle(preview):
            nonlocal token
            if not preview:
                if token is None:
                    raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请先复核当前的预览。")
                try:
                    return commands._confirm_artwork_library(token)
                except WorkbenchError:
                    window._clear_form_preview(dialog)
                    raise
            if attached_id is not None:
                report = commands.review_artwork_library_preview()
                if report["artwork_preview_id"] != attached_id:
                    raise WorkbenchError("STALE_PREVIEW", "提案已更换，请关闭后接回新提案。")
            elif mode == "import":
                report = commands._preview_artwork_file(path(), name.text(), ids, epoch, **guard)
            else:
                report = commands.preview_artwork_library(ids, mode, parameters(), epoch, **guard)
            candidate = report["artwork_preview_id"]
            try:
                stage = commands.review_artwork_library_drawing(candidate)
                result_ids = tuple(report["result_ids"])
                details.setPlainText(_summary(report, doc.drawing, stage))
                form.setRowVisible(proof, True)
                proof.render(stage, result_ids, fit=True)
                if result_ids:
                    proof.fit_selection()
                proof.render(stage, (), fit=False)
            except Exception:
                if attached_id is None:
                    commands._drop_artwork_library(candidate)
                clear()
                raise
            token = candidate
            return {"preview": [], "preview_status": "已显示独立预览；尚未提交。"}
        handle.clear = clear
        if attached_id is not None:
            dialog.finished.connect(lambda *_: commands._drop_artwork_library(attached_id))
        else:
            dialog.finished.connect(lambda *_: clear())
        return handle
    editor._show(_TITLES[mode], configure, preview=True, preview_required=True, expected_context=stamp)


def _export_form(editor, entries, stamp):
    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        form.addRow(_label("将会话中的一个独立模板另存为本地 .cad.json 文件，不覆盖已有文件，不导出字体或加工数据。"))
        name = _named(editor._choice(form, "选择图库项", [(e["name"], e["name"]) for e in entries]), "Entry")
        path = _file_choice(editor, dialog, form, True)
        report = _details(form)
        reviewed = None

        def clear():
            nonlocal reviewed
            reviewed = None
            report.clear()

        def handle(preview):
            nonlocal reviewed
            key, target = name.currentData(), path()
            if preview:
                entry = next(e for e in entries if e["name"] == key)
                report.setPlainText(_plain("将独立另存：" + json.dumps(entry, ensure_ascii=False) + "\n目标：" + target))
                reviewed = (key, target)
                return {"preview": [], "preview_status": "尚未写文件。核对模板与目标位置后再确定。"}
            if reviewed != (key, target):
                raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请重新复核名称和另存位置。")
            editor.commands._save_artwork_file(target, key, **guard)
            return {"notice": f"已将模板“{key}”另存到 {target}；当前工程未修改。"}
        handle.clear = clear
        return handle
    editor._show(_TITLES["export"], configure, preview=True, preview_required=True, expected_context=stamp)


def _paper_form(editor, ids, epoch, stamp):
    from .paper_preview import PaperPreviewWidget
    window = editor.window
    widgets = window._command_form(_TITLES["paper"])
    if widgets is None:
        return
    dialog, layout, form = widgets
    if window._context_stamp() != stamp:
        dialog.reject()
        window.status.setText("工程或选区已变，请重新打开纸面预览。")
        return
    guard = editor.commands.guard()
    dialog._close_on_context_change = True
    dialog.setMinimumWidth(460)
    form.addRow(_label("仅核对工程图形在纸上的名义位置和尺寸。不连接打印机，不代表实际打印比例已校准。"))
    options = (("仅当前选区", "selection"), ("全部可见对象", "visible")) if ids else (("全部可见对象", "visible"),)
    scope = _named(editor._choice(form, "范围", options), "PaperScope")
    page = _pair(form, "纸张尺寸 (mm)", "Page", (("宽", 210), ("高", 297)))
    horizontal = _pair(form, "左右边距 (mm)", "Margin", (("左", 10), ("右", 10)))
    vertical = _pair(form, "上下边距 (mm)", "Margin", (("上", 10), ("下", 10)))
    sizing = _named(editor._choice(form, "比例模式", (("指定比例 1:N", False), ("适合可用纸面", True))), "ScaleMode")
    scale = _named(editor._line(form, "比例分母 N（1 为原尺寸）", 1), "Scale")
    sizing.currentIndexChanged.connect(lambda *_: form.setRowVisible(scale, not sizing.currentData()))
    proof = PaperPreviewWidget()
    proof.setObjectName("artworkPaperProof")
    proof.setMinimumHeight(120)
    proof.setMaximumHeight(240)
    form.addRow(proof)
    details = _details(form)

    def clear():
        details.clear()
        proof.set_preview(None)

    def preview():
        left, right = horizontal()
        top, bottom = vertical()
        fit = sizing.currentData()
        spec = dict(scope=scope.currentData(), page_size_mm=page(), margins_mm=[left, top, right, bottom],
                    scale_denominator=1. if fit else float(scale.text()), fit=fit)
        plan = editor.commands._paper_preview_plan(ids, spec, epoch, **guard)
        proof.set_preview(plan)
        details.setPlainText(_plain(plan.summary()))
        return {"preview": [], "preview_status": "只读名义纸面预览；没有提交打印作业。"}

    dialog._repair_reset = clear
    window._command_buttons(dialog, layout, lambda: {"notice": "已关闭纸面预览，未打印。"},
                            preview=preview, guard=guard, preserve_detail=True)
    buttons = dialog.findChild(QDialogButtonBox)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("关闭")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).hide()
    dialog.open()
