"""Review guarded two-dimensional layout operations in the ordinary desktop form."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QScrollArea

from .document import WorkbenchError


def _review_text(report):
    """Keep the exact ordered preview diagnostics available without changing the proposal."""
    rows = ["设计核对（包围框顺序：左、下、右、上；毫米）"]
    if "units" in report:
        for i, item in enumerate(report["units"], 1):
            rows.append(f"单元 {i}：{'、'.join(item['ids'])}\n"
                        f"  原边界 {item['before_bounds_mm']}\n"
                        f"  新边界 {item['after_bounds_mm']}")
        overlaps = report.get("bbox_overlaps", ())
        rows.append(f"选区内不同单元包围框重叠：{len(overlaps)} 对（不等同真实轮廓干涉）")
    if report.get("mode") == "nest":
        rows.append(f"板框：{report.get('sheet_mm')}；可用区：{report.get('usable_mm')}\n"
                    f"净间隙：{report.get('gap_mm')} mm；内边距：{report.get('margin_mm')} mm")
        rows.append("仅核对入选样件相互间隔和矩形边界；不把未选对象当作障碍。")
    rows.append("不代表制造、刀具补偿或加工可行性。")
    # Full machine-readable report also exposes ordering, spacing, region and
    # membership diagnostics rather than fabricating an unsupported summary.
    rows.extend(("详细核对记录：", json.dumps(report, ensure_ascii=False, indent=2)))
    return "\n".join(rows)


def open_form(editor):
    ids = editor._selection(1, 32)
    if not ids:
        return
    c = editor.commands
    epoch = c.document.selection_epoch
    stamp = editor.window._context_stamp()

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        # Selection order is itself a witness. Never guess which member is the
        # stationary reference if the operator has not ordered the selection.
        def label(text):
            field = QLabel(text)
            field.setWordWrap(True)
            field.setTextFormat(Qt.TextFormat.PlainText)
            form.addRow(field)
            return field

        ordered = label("有序选区：" + " → ".join(ids))
        ordered.setObjectName("layoutOrderedSelection")
        options = [("请选择操作", None)]
        if len(ids) >= 2:
            options.extend((("按最后选中对象对齐", "align"),
                            ("按最后选中对象等同尺寸", "match_size"),
                            ("将选区成组", "group"),
                            ("建立二维轮廓集合", "collection")))
        if len(ids) >= 3:
            options.append(("均分间隔", "distribute"))
        options.extend((("矩形边界顺序排样", "nest"), ("调整曲线方向（反向）", "reverse")))
        groups = c.document.drawing.groups
        if groups:
            options.append(("解散群组或集合", "ungroup"))
        mode = editor._choice(form, "操作", options)
        mode.setObjectName("designLayoutMode")

        ref = label("最后选中参照（不移动）：" + ids[-1])
        horizontal = (("不调整", "none"), ("左边", "min"), ("中心", "center"), ("右边", "max"))
        vertical = (("不调整", "none"), ("底部", "min"), ("中心", "center"), ("顶部", "max"))
        x = editor._choice(form, "水平基准", horizontal)
        y = editor._choice(form, "竖直基准", vertical)
        x.setObjectName("layoutAlignX")
        y.setObjectName("layoutAlignY")
        dx = editor._choice(form, "水平间隔", horizontal + (("净间隙", "gap"),))
        dy = editor._choice(form, "竖直间隔", vertical + (("净间隙", "gap"),))
        dx.setObjectName("layoutDistributeX")
        dy.setObjectName("layoutDistributeY")
        axes = editor._choice(form, "尺寸等同方向", (("请选择", None), ("水平", "x"),
                                                     ("竖直", "y"), ("水平和竖直", "both")))
        axes.setObjectName("layoutMatchAxes")
        together = QCheckBox("将参照以外的选区作为一个整体")
        together.setObjectName("layoutAsGroup")
        form.addRow(together)

        def picked(caption):
            read = editor._point(dialog, form, guard, caption, initial=("", ""))
            widget = form.itemAt(form.rowCount() - 1, QFormLayout.ItemRole.FieldRole).widget()
            return read, widget

        corner1, row1 = picked("排样矩形第一角")
        corner2, row2 = picked("排样矩形对角")
        gap = editor._line(form, "对象间净间隙 (mm)")
        gap.setObjectName("layoutGap")
        margin = editor._line(form, "边界内净边距 (mm)")
        margin.setObjectName("layoutMargin")
        row_axis = editor._choice(form, "顺序排样方向", (("请选择", None), ("先水平", "x"), ("先竖直", "y")))
        row_axis.setObjectName("layoutRowAxis")
        nest_notice = label("仅按所选样件顺序作矩形排放；不旋转、不套孔、不避让未选对象，不保证最优，不作刀具补偿。")
        distribute_notice = label("按选择的轴和真实图形包围尺寸均分；不改变各对象的形状。")
        name = editor._line(form, "名称")
        name.setObjectName("layoutName")
        group = editor._choice(form, "要解除的组", [("请选择明确的组", None)] +
                               [(f"{g.name}（{g.id}）", g.id) for g in groups])
        group.setObjectName("layoutGroup")
        group_notice = label("原对象 ID、图层和来源保持；请先选全需要操作的组成员。")
        reverse_notice = label("反向改变曲线的走向，而非镜像或掉头加工路径。")

        def visibility(*_):
            selected = mode.currentData()
            for rows, visible in (
                ((ref, together), selected in ("align", "match_size")),
                ((x, y), selected == "align"),
                ((axes,), selected == "match_size"),
                ((dx, dy, distribute_notice), selected == "distribute"),
                ((row1, row2, gap, margin, row_axis, nest_notice), selected == "nest"),
                ((name,), selected in ("group", "collection")),
                ((group,), selected == "ungroup"),
                ((group_notice,), selected in ("group", "collection", "ungroup")),
                ((reverse_notice,), selected == "reverse"),
            ):
                for field in rows:
                    form.setRowVisible(field, visible)

        mode.currentIndexChanged.connect(visibility)
        visibility()

        def request():
            selected = mode.currentData()
            if selected is None:
                raise WorkbenchError("INVALID_ARGUMENT", "请选择布局操作。")
            spec = dict(operation="layout", mode=selected)
            if selected == "align":
                spec.update(reference_id=ids[-1], x=x.currentData(), y=y.currentData(),
                            as_group=together.isChecked())
            elif selected == "match_size":
                spec.update(reference_id=ids[-1], axes=axes.currentData(), as_group=together.isChecked())
            elif selected == "distribute":
                spec.update(x=dx.currentData(), y=dy.currentData())
            elif selected == "nest":
                spec.update(corner1_mm=list(corner1()), corner2_mm=list(corner2()),
                            gap_mm=float(gap.text()), margin_mm=float(margin.text()), row_axis=row_axis.currentData())
            elif selected in ("group", "collection"):
                spec.update(name=name.text().strip())
            elif selected == "ungroup":
                spec.update(group_id=group.currentData())
            return spec

        details = QLabel()
        details.setTextFormat(Qt.TextFormat.PlainText)
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.setObjectName("layoutPreviewDetails")
        details.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(details)
        scroll.setMinimumHeight(120)
        scroll.setMaximumHeight(180)
        form.addRow(scroll)
        form.setRowVisible(scroll, False)
        token = None

        def clear():
            nonlocal token
            if token is not None:
                c._drop_design_repair(token)
            token = None
            details.clear()
            form.setRowVisible(scroll, False)

        def action(preview):
            nonlocal token
            if preview:
                result = c.preview_design_repair(ids, request(), epoch, **guard)
                token = result["repair_preview_id"]
                details.setText(_review_text(result["layout_diagnostics"]))
                form.setRowVisible(scroll, True)
                return result
            return c._confirm_design_repair(token)

        action.clear = clear
        dialog.finished.connect(lambda *_: clear())
        return action

    editor._show("分组、对齐与排样", configure, preview=True, preview_required=True, expected_context=stamp)
