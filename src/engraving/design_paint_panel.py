"""Mouse and external-proposal review of project-only design appearance."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QWidget)

from .canvas import Canvas
from .design_paint import MAX_MEMBERS, binding_state
from .document import WorkbenchError

_ACTIONS = (("设置填充与轮廓", "apply"), ("清除外观，恢复图形原色", "clear"),
            ("外观置顶", "front"), ("外观置底", "back"))
_NAMES = {key: label for label, key in _ACTIONS}


def _label(text, name=""):
    label = QLabel(text, objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _color_field(form, caption, enable_caption, name, value, default):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    enabled = QCheckBox(enable_caption, objectName=name + "Enabled")
    enabled.setChecked(value is not None)
    rgb = QLineEdit(value or default, objectName=name + "RGB")
    rgb.setAccessibleName(caption + " #RRGGBB")
    rgb.setMaxLength(7)
    choose = QPushButton("选色…", objectName=name + "Pick")
    choose.setAccessibleName("选择" + caption)
    choose.setAutoDefault(False)
    for widget in (enabled, rgb, choose):
        layout.addWidget(widget)

    def toggle(state):
        rgb.setEnabled(state)
        choose.setEnabled(state)

    def pick():
        current = QColor(rgb.text())
        chosen = QColorDialog.getColor(current if current.isValid() else QColor(default), row, caption)
        if chosen.isValid():
            rgb.setText(chosen.name().upper())

    enabled.toggled.connect(toggle)
    toggle(enabled.isChecked())
    choose.clicked.connect(pick)
    form.addRow(caption, row)
    return row, lambda: rgb.text().strip() if enabled.isChecked() else None


def _scope(drawing, ids):
    """Report actual stored styles and their positions, not a simulated CAM layer."""
    selected = set(ids)
    rows = []
    covered = set()
    by_id = None
    for pos, paint in enumerate(drawing.design_paints, start=1):
        overlap = selected.intersection(paint.ids)
        if not overlap:
            continue
        covered.update(overlap)
        if by_id is None:
            by_id = {entity.id: entity for entity in drawing.entities}
        state = binding_state(paint, by_id)
        note = "（绑定已变，不显示此旧外观）" if state != "current" else ""
        stroke = (paint.stroke_rgb or "原对象/图层色") if paint.stroke_visible else "隐藏"
        rows.append(f"第 {pos}/{len(drawing.design_paints)} 层外观（从底向上）："
                    f"填充 {paint.fill_rgb or '无'}，轮廓 {stroke}，不透明度 {paint.opacity}%；"
                    f"成员 {', '.join(paint.ids)}{note}")
    if unstyled := [k for k in ids if k not in covered]:
        rows.append("无独立设计外观：" + ", ".join(unstyled))
    return "\n".join(rows)


def open_form(editor, external=False):
    window, commands = editor.window, editor.commands
    doc = commands.document
    ids, epoch, stamp = list(doc.selection), doc.selection_epoch, window._context_stamp()
    attached_id = None
    if external:
        try:
            attached = commands.review_design_paint_preview()
        except WorkbenchError as error:
            window.status.setText(str(error))
            return
        if attached["parameters"]["action"] not in _NAMES or attached["entity_ids"] != ids:
            window.status.setText("提案与当前选区不一致或操作未知，不能确认。")
            return
        attached_id = attached["design_paint_preview_id"]
    elif not editor._selection(1, MAX_MEMBERS):
        return
    before = doc.drawing
    original_report = _scope(before, ids)
    targets = set(ids)
    current = next((p for p in before.design_paints if set(p.ids) == targets), None)

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setMinimumWidth(440)
        form.addRow(_label(("这是外部提案，请亲自预览并确认。" if external else "") +
                           "只改设计图的填充、轮廓和显示顺序。不会改变几何、加工角色或生成刀路。"
                           "填充只接受同一图层上经检查的闭环；孔保持镂空。图层显隐/冻结仍由图层属性控制。"))
        action = specification = None
        if not external:
            action = editor._choice(form, "操作", _ACTIONS)
            action.setObjectName("designPaintAction")
            fill, fill_value = _color_field(form, "填充色", "填充闭合区域", "designFill",
                                            current.fill_rgb if current else None, "#B88B5A")
            stroke_on = QCheckBox("显示轮廓（不勾选仅隐藏设计描边）", objectName="designStrokeVisible")
            stroke_on.setChecked(current.stroke_visible if current else True)
            form.addRow(stroke_on)
            stroke, stroke_value = _color_field(form, "轮廓色", "指定颜色，不继承原色", "designStroke",
                                                current.stroke_rgb if current else None, "#393D42")
            opacity = editor._integer(form, "不透明度", current.opacity if current else 100, 0, 100)
            opacity.setObjectName("designPaintOpacity")
            opacity.setSuffix("%")
            stroke_on.toggled.connect(stroke.setEnabled)
            stroke.setEnabled(stroke_on.isChecked())

            def sync(*_):
                for widget in (fill, stroke_on, stroke, opacity):
                    form.setRowVisible(widget, action.currentData() == "apply")

            action.currentIndexChanged.connect(sync)

            def specification():
                if action.currentData() != "apply":
                    return None
                return dict(fill_rgb=fill_value(), stroke_rgb=stroke_value(), stroke_visible=stroke_on.isChecked(),
                            opacity=opacity.value())

        report_label = _label("", "designPaintReport")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(report_label)
        scroll.setMinimumHeight(65)
        scroll.setMaximumHeight(120)
        form.addRow(scroll)
        mini = Canvas()
        mini.setObjectName("designPaintProof")
        mini.setAccessibleName("未提交的设计外观预览")
        mini.setMinimumHeight(140)
        mini.setMaximumHeight(215)
        # The extra view must not accept selection edits or mask the actual colours with selection pens.
        mini.setInteractive(False)
        mini.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        mini.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        form.addRow(mini)
        form.setRowVisible(mini, False)
        report_label.setText("原外观：\n" + original_report)
        token = None

        def clear():
            nonlocal token
            if token is not None and attached_id is None:
                commands._drop_design_paint(token)
            token = None
            form.setRowVisible(mini, False)
            report_label.setText("原外观：\n" + original_report)

        def handle(preview):
            nonlocal token
            if not preview:
                if token is None:
                    raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请先核对有效的外观预览。")
                try:
                    return commands._confirm_design_paint(token)
                except WorkbenchError:
                    window._clear_form_preview(dialog)
                    raise
            if attached_id is not None:
                report = commands.review_design_paint_preview()
                if report["design_paint_preview_id"] != attached_id:
                    raise WorkbenchError("STALE_PREVIEW", "外部外观提案已更换，请重新接回。")
            else:
                report = commands.preview_design_paint(entity_ids=ids, action=action.currentData(),
                                                       specification=specification(), selection_epoch=epoch,
                                                       **guard)
            candidate = report["design_paint_preview_id"]
            try:
                stage = commands.review_design_paint_drawing(candidate)
                form.setRowVisible(mini, True)
                # Fit the actual selected shapes, then remove selection highlights without changing the view.
                mini.render(stage, tuple(ids), fit=True)
                mini.fit_selection()
                mini.render(stage, (), fit=False)
                rings = report["review"].get("rings") or []
                names = {"outer": "外环", "hole": "孔", "island": "岛"}
                roles = "；".join(names.get(r["role"], "未分类") + " " + r["id"] for r in rings)
                report_label.setText(_NAMES[report["parameters"]["action"]] + " · 预览尚未提交\n原外观：\n" +
                                     original_report + "\n预览外观：\n" + _scope(stage, ids) +
                                     (("\n区域：" + roles) if roles else ""))
            except Exception:
                form.setRowVisible(mini, False)
                if attached_id is None:
                    commands._drop_design_paint(candidate)
                raise
            token = candidate
            return {**report, "preview": [], "preview_status": "设计外观预览尚未提交；不生成刀路。"}

        handle.clear = clear
        if attached_id is not None:
            dialog.finished.connect(lambda *_: commands._drop_design_paint(attached_id))
        else:
            dialog.finished.connect(lambda *_: clear())
        return handle

    title = "接回外部外观提案" if external else "绘制外观与填充"
    editor._show(title, configure, preview=True, preview_required=True, expected_context=stamp)
