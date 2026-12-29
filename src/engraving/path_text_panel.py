"""Place an editable text master on an explicitly picked design curve, then review it."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QScrollArea

from .document import WorkbenchError
from .editable_text_panel import _plain
from .geometry import geometry_type

_BASELINES = frozenset(("LINE", "ARC", "CIRCLE", "POLYLINE", "CURVECHAIN"))
_TITLES = {"bind": "沿基线排字", "detach": "解除文字基线关联",
           "outlines": "制作沿线文字轮廓副本", "external": "接回外部沿线排字提案"}


def _mm(field):
    raw = field.text().strip()
    if not 1 <= len(raw) <= 96:
        raise ValueError("请输入毫米数值（最多 96 个字符）。")
    try:
        exact = Decimal(raw)
        value = float(exact)
    except (ValueError, InvalidOperation, OverflowError) as exc:
        raise ValueError("请输入有限的毫米数值。") from exc
    if not isfinite(value) or (exact and not value) or (exact == exact.to_integral_value() and exact != value):
        raise ValueError("毫米数值在本工作台不可表示；不会把非零距离吞为零。")
    return value


def _pick_baseline(editor, text_id):
    window, commands = editor.window, editor.commands
    if not window._switch_command():
        return
    doc = commands.document
    if doc.selection != (text_id,):
        return
    stamp = window._context_stamp()
    guard = commands.guard()
    serial = window._command_serial
    candidates = frozenset(e.id for e in doc.drawing.entities if e.id != text_id
                           and e.id in window.canvas.items_by_id and geometry_type(e.geometry) in _BASELINES)
    if not candidates:
        window.status.setText("没有可见的线弧基线。请先绘制一条直线、圆弧或受支持的线弧链。")
        return
    buttons, _ = window._show_drawing_buttons(cancel_caption="取消拾基线", cancel_name="cancelPathTextPick")
    window._pick_guard = guard

    def done(key):
        if not window._retire_drawing_buttons(buttons):
            return
        window._pick_guard = None
        if window._command_serial != serial or window._context_stamp() != stamp or commands.document is not doc:
            return  # A stale picker must not replace a newer selection or open a new command.
        if key is None:
            window.status.setText("已取消拾取；文字未修改。")
            return
        if key not in candidates:
            return
        commands.select_entities([text_id, key])
        if (window._command_serial == serial and commands.document is doc and commands.guard() == guard
                and doc.selection == (text_id, key)):
            open_form(editor, "bind")

    window.status.setText("点选文字要沿用的基线；Esc 取消。原基线不会被移动。")
    window.canvas.begin_pick(done, reference_ids=candidates, reference_ambiguous=lambda:
                             window.status.setText("命中多条基线，请放大或换个位置。"))


def _message(report):
    params, review = report["parameters"], report["review"]
    target = " → ".join(report["entity_ids"])
    action = params["action"]
    heading = _TITLES[action]
    first = report["before"][0]
    body = [heading, "原文字：" + _plain(first.get("text", "")), "对象（文字 → 基线）：" + target,
            "结果对象数：" + str(len(report["result_ids"]))]
    # Source objects are described by stable IDs, never by truncated glyph coordinates.
    # Include review warnings (missing face / changed baseline / projected collision).
    if first.get("baseline_id"):
        body.append("原关联基线：" + first["baseline_id"])
    state = {"current": "与当前基线一致", "changed": "基线已变更", "missing": "原基线已删除",
             "not_bound": "此前未关联"}.get(review.get("baseline_state"), "未核对")
    body.append("基线状态：" + state)
    layout = params.get("layout")
    if layout is not None:
        align = {"start": "字串起始侧", "center": "字串中部", "end": "字串末端侧"}[layout["alignment"]]
        body.append(f"基准距离 {layout['distance_mm']} mm；左法向偏移 {layout['offset_mm']} mm；{align}对齐。")
        body.append(("逆向" if layout["reverse"] else "正向") + "排列；" +
                    ("各字随切线旋转。" if layout["orientation"] == "tangent" else "各字保持水平正立。"))
    font = review["font"]
    body.append("实际字形：" + _plain(font.get("message") or font.get("used_family") or "不可用"))
    if "copied_rings" in review:
        body.append(f"将新增 {review['copied_rings']} 个独立轮廓；保留母版，不分配加工角色。")
    body.extend((report.get("notice", ""), "核对明细：" + _plain(json.dumps(review, ensure_ascii=False, indent=2))))
    return "\n".join(body)


def open_form(editor, mode):
    window, commands = editor.window, editor.commands
    doc = commands.document
    ids, epoch, stamp = list(doc.selection), doc.selection_epoch, window._context_stamp()
    attached = first = None
    if mode == "external":
        try:
            attached = commands.review_path_text_preview()
        except WorkbenchError as error:
            window.status.setText(str(error))
            return
        action = attached["parameters"]["action"]
        if action not in {"bind", "detach", "outlines"}:
            window.status.setText("提案操作未知，不能确认。")
            return
    elif mode in {"bind", "detach", "outlines"}:
        action = mode
        if len(ids) not in ((1, 2) if mode == "bind" else (1,)):
            window.status.setText("先点选文字，再点此命令拾取基线；也可以按顺序选中文字和基线。" if mode == "bind"
                                  else "请单独选中已关联基线的文字。")
            return
        first = commands.get_entity(doc.id, ids[0])
        if mode == "bind":
            if first["type"] not in {"EDITABLE_TEXT", "PATH_TEXT"}:
                window.status.setText("应先选择文字母版，再选择基线，不能从轮廓反推文字。")
                return
            if len(ids) == 1:
                _pick_baseline(editor, ids[0])
                return
            if commands.get_entity(doc.id, ids[1])["type"] not in _BASELINES:
                window.status.setText("第二个选中对象应为受支持的线弧基线。")
                return
        elif first["type"] != "PATH_TEXT":
            window.status.setText("此命令需要已绑定基线的文字母版。")
            return
    else:
        raise ValueError("未知沿线排字入口。")

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setMinimumWidth(450)
        hint = QLabel()
        hint.setTextFormat(Qt.TextFormat.PlainText)
        hint.setWordWrap(True)
        if attached is not None:
            hint.setText("这是外部提议，尚未改图。" + _TITLES[action] + "：请核对当前预览后确定或取消。")
        elif action == "bind":
            hint.setText("文字：" + _plain(first["text"]) + "\n基线：" + ids[1]
                         + "\n按行进方向核对起点、文字朝向和留白。反向不改变原字符串。")
        elif action == "detach":
            hint.setText("解除关联后，原文将在母版保存的原始锚点恢复普通排版；不删除基线。")
        else:
            hint.setText("将创建独立的设计轮廓副本。原文与基线均保留，不生成刀路。")
        form.addRow(hint)
        layout_input = lambda: None
        if action == "bind" and attached is None:
            saved = first.get("layout", {})
            d = editor._line(form, "从行进方向起点量取的基准距离 (mm)", saved.get("distance_mm", 0))
            o = editor._line(form, "沿左法线偏移 (mm)", saved.get("offset_mm", 0))
            d.setObjectName("pathTextDistance")
            o.setObjectName("pathTextOffset")
            align = editor._choice(form, "文字基准", (("起始侧", "start"), ("中部", "center"), ("末端侧", "end")))
            orientation = editor._choice(form, "文字朝向", (("随切线旋转", "tangent"), ("保持水平正立", "upright")))
            align.setObjectName("pathTextAlignment")
            orientation.setObjectName("pathTextOrientation")
            align.setCurrentIndex(align.findData(saved.get("alignment", "start")))
            orientation.setCurrentIndex(orientation.findData(saved.get("orientation", "tangent")))
            reverse = QCheckBox("从基线另一端反向排字", objectName="pathTextReverse")
            reverse.setChecked(saved.get("reverse", False))
            form.addRow(reverse)

            def layout_input():
                return dict(distance_mm=_mm(d), offset_mm=_mm(o), alignment=align.currentData(),
                            reverse=reverse.isChecked(), orientation=orientation.currentData())

        details = QLabel(objectName="pathTextReport")
        details.setWordWrap(True)
        details.setTextFormat(Qt.TextFormat.PlainText)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(details)
        scroll.setMaximumHeight(175)
        scroll.setMinimumHeight(100)
        form.addRow(scroll)
        form.setRowVisible(scroll, attached is not None)
        if attached is not None:
            details.setText(_message(attached))
        rights = None
        if action == "outlines":
            rights = QCheckBox("我已核对本次实际使用的字体，并确认获准将字形转换为设计轮廓。")
            rights.setObjectName("pathTextOutlineRights")
            # This acknowledgement is local and separate from the AI request.
            # Having to press Preview again must clear, not carry, old consent.
            rights.setProperty("refreshesPreview", True)
            rights.setEnabled(False)
            form.addRow(rights)

        token = None

        def clear():
            nonlocal token
            if token is not None and attached is None:
                commands._drop_path_text(token)
            token = None
            if rights is not None:
                rights.setChecked(False)
                rights.setEnabled(False)
            if attached is None:
                details.clear()
                form.setRowVisible(scroll, False)

        def handle(preview):
            nonlocal token
            if not preview:
                if action == "outlines":
                    if rights is None or not rights.isEnabled() or not rights.isChecked():
                        raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请先核对并确认本次字体轮廓转换权。")
                    return commands._confirm_path_text(token, outline_rights_confirmed=True)
                return commands._confirm_path_text(token)
            if attached is None:
                report = commands.preview_path_text(entity_ids=ids, action=action, layout=layout_input(),
                                                    selection_epoch=epoch, **guard)
            else:
                report = commands.review_path_text_preview()
                if (report["path_text_preview_id"] != attached["path_text_preview_id"]
                        or report["parameters"]["action"] != action):
                    raise WorkbenchError("STALE_PREVIEW", "外部提案已更换；请重新接回，不能继续确认旧方案。")
            token = report["path_text_preview_id"]
            details.setText(_message(report))
            form.setRowVisible(scroll, True)
            if rights is not None:
                rights.setEnabled(True)
            return {**report, "preview_status": _TITLES[action] + "：预览尚未写入工程。"}

        handle.clear = clear
        if attached is None:
            dialog.finished.connect(lambda *_: clear())
        else:
            dialog.finished.connect(lambda *_: commands._drop_path_text(attached["path_text_preview_id"]))
        return handle

    editor._show(_TITLES[mode], configure, preview=True, preview_required=True, expected_context=stamp)
