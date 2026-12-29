"""Whole-drawing inventory: explicit provenance, shared selection and desktop-only review."""
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
)
from shiboken6 import isValid

from .command_catalog import tag_entry
from .document import WorkbenchError
from .geometry import geometry_dict, geometry_type

_PAGE = 50
_CATEGORY = {"all": "全部", "missing": "原件缺失", "conflict": "角色冲突", "unclassified": "未分类",
             "modified": "几何已改", "current_only": "新增或无原序", "restricted": "受限图层",
             "unchanged": "原几何未改", "unknown": "来源未知", "annotation": "只读标注"}
_STATE = {"missing": "原件缺失", "unchanged": "几何未改", "modified": "几何已改",
          "current_only": "不在原序中", "unknown": "来源未知"}
_ROLE = {"on_line": "沿线", "region": "区域", "outline": "外框", "ignore": "忽略"}
_NOTE = {"hold": "暂留", "keepout": "禁入", "island": "岛", "pocket": "型腔", "frame": "框", "line": "线"}
_ISSUE = {"ORIGINAL_OBJECT_MISSING": "原件缺失", "ORIGINAL_GEOMETRY_MODIFIED": "原几何已改",
          "UNCLASSIFIED_ROLE": "未分类", "ROLE_CONFLICT": "角色冲突", "OPEN_REGION_REVIEW": "区域曲线开口，待核",
          "NON_CURVE_ROLE": "非曲线角色待核", "SOURCE_ANNOTATION_ONLY": "只读来源标注",
          "REVIEW_ONLY_ROLE_WITH_ACTIVE_ROLE": "来源标注与当前角色待核",
          "LAYER_HIDDEN": "图层不可见", "LAYER_LOCKED": "图层锁定"}

def setup_menus(w, view, edit):
    w._action(view, "整图原序与角色清单…", tag_entry("view.sheet.inventory", lambda: open_inventory(w)))
    w._action(edit, "接回整图修整提案…", tag_entry("edit.sheet.review", lambda: open_review(w)))

def _label(name, text=""):
    widget = QLabel(objectName=name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setText(text)
    return widget

def _button(line, key, title, action):
    b = QPushButton(title, objectName="sheet" + key)
    b.setAutoDefault(False)
    line.addWidget(b)
    b.clicked.connect(lambda _=False: action())
    return b

def _role(value):
    if value is None:
        return "无"
    return _ROLE.get(value, _NOTE.get(value, str(value)))

def _proposals(raw):
    if not raw.strip():
        return None
    if len(raw) > 16_384 * 40:
        raise WorkbenchError("INVALID_ARGUMENT", "角色建议超过原序索引可容纳的范围。")
    result = []
    for i, line in enumerate(raw.splitlines(), 1):
        pair = line.strip().split()
        if not pair:
            continue
        if (len(pair) != 2 or not re.fullmatch(r"[1-9][0-9]{0,4}", pair[0])
                or pair[1] not in (*_ROLE, *_NOTE, "null")):
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {i} 行须为“原序号 角色”，如 3 on_line。")
        result.append({"ordinal": int(pair[0]), "role": None if pair[1] == "null" else pair[1]})
    return result

def open_review(w, expected_token=None):
    c, stamp = w.commands, w._context_stamp()
    try:
        initial = c.review_sheet_preview()
        ticket = initial["sheet_preview_id"]
        if expected_token is not None and expected_token != ticket:
            raise WorkbenchError("STALE_PREVIEW", "修整提案已被替换；不会接回新的提案。")
    except WorkbenchError as exc:
        w.status.setText(str(exc))
        return

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setObjectName("sheetReviewDialog")
        form.addRow(_label("sheetReviewIntro", "预览不会写入。核对原序、对象及图上叠加后，选择“确定”才写入；取消保留原图。"))
        detail = QPlainTextEdit(objectName="sheetReviewDetail")
        detail.setReadOnly(True)
        detail.setProperty("refreshesPreview", True)
        form.addRow(detail)
        shown = False

        def clear():
            nonlocal shown
            shown = False
            detail.clear()

        def act(preview):
            nonlocal shown
            if not preview:
                if not shown:
                    raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "尚未核对这份提案。")
                try:
                    result = c._confirm_sheet_preview(ticket, workspace=w.workspace)
                except WorkbenchError:
                    w._clear_form_preview(dialog)
                    raise
                return {**(result or {}), "notice": "已完成本次图形修整，可在同一工程撤销。"}
            report = c.review_sheet_preview()
            if (report["sheet_preview_id"] != ticket or report["document_id"] != guard["document_id"]
                    or report["revision"] != guard["expected_revision"]
                    or report["selection_epoch"] != stamp[2] or report["requires_local_confirmation"] is not True
                    or report["changes_machining"] is not False or report["action"] not in ("role", "restore")):
                raise WorkbenchError("STALE_PREVIEW", "实际票据或工程已变化，请关闭后重新接回。")
            stage = c._review_sheet_preview(ticket)
            entities = {ent.id: ent for ent in stage.entities}
            lines, overlays = [], []
            for row in report["rows"]:
                key = row.get("current_id") or row["original_id"]
                if key not in entities or (row["ordinal"] is not None and key != row["original_id"]):
                    raise WorkbenchError("PREVIEW_MISMATCH", "预览几何与明示原序不符。")
                e = entities[key]
                if geometry_type(e.geometry) != row["geometry_type"]:
                    raise WorkbenchError("PREVIEW_MISMATCH", "预览对象类型不符。")
                desc = (f"从同源文件恢复 {row['geometry_type']}；不恢复加工角色" if report["action"] == "restore"
                        else f"角色：{_role(row['before_role'])} → {_role(row['after_role'])}；几何不变")
                origin = f"原序 #{row['ordinal']}" if row["ordinal"] is not None else "当前对象（无原序）"
                lines.append(f"{origin} · {key}\n{desc}")
                overlays.append({"type": geometry_type(e.geometry), **geometry_dict(e.geometry)})
            if not overlays:
                raise WorkbenchError("PREVIEW_MISMATCH", "提案没有任何可核对的对象。")
            if report["action"] == "role":
                operations = report["newly_stale_operation_count"]
                plans = report["newly_stale_plan_count"]
                if type(operations) is not int or type(plans) is not int or min(operations, plans) < 0:
                    raise WorkbenchError("PREVIEW_MISMATCH", "未取得有效的依赖影响统计。")
                lines.append(f"将新增过期：{operations} 道工序、{plans} 个方案。不会在这里重算。")
                if operations or plans:
                    lines.append("确认后请逐项复核受影响的依赖，旧结果不能当作本次加工依据。")
                lines.append("这是设计角色核定；不证明整幅区域有效或可直接加工。")
            detail.setPlainText("\n".join(lines))
            shown = True
            return {"preview": overlays, "preview_status": "核对图上叠加及明细；不会计算刀路。"}

        act.clear = clear
        dialog.finished.connect(lambda *_: c._drop_sheet_preview(ticket))
        return act
    w.editor._show("核对整图修整提案", configure, preview=True, preview_required=True, expected_context=stamp)


def open_inventory(w, *, saved=None):
    """Rows are review data. Only the explicit locate button changes shared selection."""
    parts = w._command_form("整图原序与角色清单")
    if not parts:
        return
    dialog, layout, form = parts
    dialog.setObjectName("sheetInventoryDialog")
    dialog._close_on_context_change = True
    dialog.resize(810, 660)
    c, doc, stamp, serial = w.commands, w.commands.document, w._context_stamp(), w._command_serial
    guard = c.guard()
    saved = saved or {}
    header = c.inspect_r12_source_index(**guard)
    source = QComboBox(objectName="sheetSource")
    source.addItem("只读浏览，不绑定原文件", None)
    if header["status"] == "recorded":
        source.addItem("导入实例 " + header["source_id"], header["source_id"])
    digest = QLineEdit(objectName="sheetDigest")
    digest.setPlaceholderText("独立核对原文件后粘贴完整 SHA-256；角色建议与恢复均需显式绑定")
    digest.setMaxLength(128)
    form.addRow("来源", source)
    form.addRow("原件摘要", digest)
    proposal = QPlainTextEdit(objectName="sheetProposals")
    proposal.setMaximumHeight(55)
    proposal.setPlaceholderText("每行：原序号 角色（on_line / region / outline / ignore / null）。hold、keepout、island、pocket、frame、line 只作标注。")
    form.addRow("外部角色建议（可选）", proposal)
    category = QComboBox(objectName="sheetCategory")
    for k, v in _CATEGORY.items():
        category.addItem(v, k)
    form.addRow("筛选", category)
    lookup = QLineEdit(objectName="sheetLookup")
    lookup.setMaxLength(256)
    lookup.setPlaceholderText("输入 #原序号 或完整对象 ID；留空查看当前筛选")
    form.addRow("精确定位", lookup)
    top = QHBoxLayout()
    layout.addLayout(top)
    table = QTableWidget(0, 7, objectName="sheetRows")
    table.setHorizontalHeaderLabels(["原序", "几何状态", "图层 / 类型", "当前角色", "建议", "待核项", "对象 ID"])
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().hide()
    layout.addWidget(table, 1)
    status = _label("sheetStatus")
    layout.addWidget(status)
    bar = QHBoxLayout()
    layout.addLayout(bar)
    role = QComboBox(objectName="sheetResolveTo")
    role.addItem("请选择目标角色…", "-")
    for k, v in _ROLE.items():
        role.addItem(v, k)
    role.addItem("明确清除角色", None)
    bar.addWidget(role)
    cancel = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    cancel.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    cancel.rejected.connect(dialog.reject)
    layout.addWidget(cancel)

    result, start, generation = None, 0, 0

    def live():
        return (isValid(w) and isValid(dialog) and w._operation_form is dialog and w._command_serial == serial
                and w.commands.document is doc and w._context_stamp() == stamp and w.isVisible()
                and not w.isMinimized() and not dialog.isMinimized() and dialog.isVisible())

    def row():
        n = table.currentRow()
        return result["rows"][n] if result and 0 <= n < len(result["rows"]) else None

    def binding():
        sid = source.currentData()
        if sid is None:
            if digest.text().strip() or proposal.toPlainText().strip():
                raise WorkbenchError("INVALID_ARGUMENT", "先选择来源实例并明确填写原文件摘要。")
            return {"source_id": None, "source_sha256": None}
        sha = digest.text().strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise WorkbenchError("INVALID_ARGUMENT", "需要完整的原 DXF SHA-256。")
        return {"source_id": sid, "source_sha256": sha}

    def update(*_):
        r = row()
        bound = source.currentData() is not None and result is not None
        restricted = r is None or bool({"LAYER_LOCKED","LAYER_HIDDEN"} & set(r["issues"]))
        can_locate = r is not None and r["current_id"] in w.canvas.items_by_id and not restricted
        locate.setEnabled(can_locate)
        edit.setEnabled(bool(can_locate and (r["ordinal"] is None or (bound and r["geometry_status"] == "unchanged"))
                             and (r["current_id"],) == doc.selection
                             and role.currentData() not in ("-",r["current_role"])))
        restore.setEnabled(bool(bound and r is not None and r["geometry_status"] == "missing"))
        prev.setEnabled(bool(result and start))
        nxt.setEnabled(bool(result and result["next_offset"] is not None))

    def invalidate(*_):
        nonlocal result, start, generation
        generation += 1
        result, start = None, 0
        table.setRowCount(0)
        status.setText("输入已变，点击查询；仅核对，不推定缺件、闭合或加工许可。")
        update()

    def read(offset=0):
        nonlocal result, start
        if not live():
            return
        invalidate()
        gen = generation
        try:
            q = lookup.text().strip()
            if q.startswith("#") and not re.fullmatch(r"#[1-9][0-9]{0,4}", q):
                raise WorkbenchError("INVALID_ARGUMENT", "原序号格式示例：#3。")
            p = c.review_sheet_inventory(**guard, **binding(), proposals=_proposals(proposal.toPlainText()),
                category="all" if q else category.currentData(), offset=offset, limit=_PAGE,
                lookup_ordinal=int(q[1:]) if q.startswith("#") else None, lookup_id=q if q and not q.startswith("#") else None)
            if not live() or generation != gen:
                return
            if (p["document_id"] != stamp[0] or p["revision"] != stamp[1] or p["selection_epoch"] != stamp[2]
                    or len(p["rows"]) > _PAGE):
                raise WorkbenchError("PREVIEW_MISMATCH", "返回的清单不属于当前工程版本。")
            table.setRowCount(len(p["rows"]))
            for n, r in enumerate(p["rows"]):
                key = r["current_id"] or r["original_id"] or "—"
                fields = (f"#{r['ordinal']}" if r["ordinal"] is not None else "无原序",
                          _STATE.get(r["geometry_status"], r["geometry_status"]),
                          f"{r['layer'] or '—'} / {r['geometry_type'] or r['original_type'] or '—'}",
                          _role(r["current_role"]) if r["current_id"] else "不适用",
                          _role(r["proposed_role"]) if r["role_proposed"] else "未提议",
                          "、".join(_ISSUE.get(i,i) for i in r["issues"]) or "—", key)
                for j, value in enumerate(fields):
                    table.setItem(n,j,QTableWidgetItem(value))
            result, start = p, offset
            table.resizeColumnsToContents()
            index_status = "未记录原序，缺件未知。" if p["source_status"] == "unknown" else "记录原序；不是来源认证。"
            keys = ("missing","conflict","unclassified") if p["missing_determinable"] else ("conflict","unclassified")
            summary = "；".join(f"{_CATEGORY[k]} {p['counts'][k]}" for k in keys)
            status.setText(f"{index_status} {summary}。本次命中 {p['total']} 项；当前页 {len(p['rows'])} 项。"
                           + ("  精确定位不受筛选限制。" if q else ""))
            if len(p["rows"]) == 1:
                table.selectRow(0)
        except WorkbenchError as e:
            if live() and generation == gen:
                status.setText(str(e))
        update()

    def from_selection():
        if not live():
            return
        if len(doc.selection) != 1:
            status.setText("先在画布中单选一个对象，再按当前选区反查。")
            return
        lookup.setText(doc.selection[0])
        read()

    def select_exact(key, *, from_pick=False):
        current = lambda: (isValid(dialog) and w._operation_form is dialog and w.commands.document is doc
                           and w._context_stamp() == stamp and w._command_serial == serial
                           and w.isVisible() and not w.isMinimized() and (from_pick or live()))
        if not current():
            return
        # Preserve user-provided fields, but never carry rows/tickets across a selection epoch.
        state = dict(sid=source.currentData(), sha=digest.text(), proposals=proposal.toPlainText(), lookup=key)
        try:
            query = {"scope":"drawing","entity_id":key,"layer_state":"selectable"}
            matched = c.query_selection_candidates(query, **guard, limit=1)
            if matched["total"] != 1 or not current():
                raise WorkbenchError("STALE_SELECTION", "这件图形已不可选择。")
            dialog.accept()
            if w._operation_form is not None or w._context_stamp() != stamp or w._command_serial != serial:
                return
            c.confirm_selection_candidates(query, [key], matched["candidate_hash"], **guard, expected_selection_epoch=stamp[2])
            if w.commands.document is doc and c.guard() == guard and w._command_serial == serial and doc.selection == (key,):
                open_inventory(w, saved=state)
        except WorkbenchError as exc:
            w.status.setText(str(exc))

    def locate_row():
        r = row()
        if live() and r and locate.isEnabled():
            select_exact(r["current_id"])

    def pick():
        if not live():
            return
        layers = {l.name.casefold(): l for l in doc.drawing.layers}
        keys = frozenset(e.id for e in doc.drawing.entities if e.id in w.canvas.items_by_id
                         and layers[e.layer.casefold()].visible and not layers[e.layer.casefold()].locked)
        if not keys:
            status.setText("没有可拾取的可见、未锁定对象。")
            return
        w._start_form_pick(dialog, guard, "在画布单击一个对象反查其原序；Esc 取消。",
                           lambda key: select_exact(key, from_pick=True) if key in keys else None,
                           reference_ids=keys, mouse_cancel=True,
                           reference_ambiguous=lambda: w.status.setText("命中不唯一；请放大后重新拾取或输入稳定 ID。"))

    def stage(what):
        r = row()
        if not live() or not r or not (edit if what == "role" else restore).isEnabled():
            return
        gen = generation
        try:
            origin = binding()
            if what == "role":
                identity = ({"entity_id": r["current_id"]} if r["ordinal"] is None
                            else {**origin, "ordinal": r["ordinal"]})
                report = c.preview_sheet_role_resolution(**guard, **identity, selection_epoch=stamp[2],
                                    expected_role=r["current_role"], role=role.currentData())
            else:
                path, _ = QFileDialog.getOpenFileName(dialog, "选择工作区中的同一份原 DXF", str(w.workspace), "DXF (*.dxf)")
                if not path or not live() or gen != generation or row() is not r:
                    return
                try:
                    # Preserve the literal chosen path: the guarded reader must see and refuse
                    # links/junctions rather than silently substituting their resolved targets.
                    relative = Path(path).relative_to(Path(w.workspace).absolute()).as_posix()
                except ValueError:
                    raise WorkbenchError("INVALID_ARGUMENT", "请选择工作区内的同源 DXF。") from None
                report = c.preview_sheet_restore(**guard, **origin, ordinals=[r["ordinal"]],
                             source_path=relative, workspace=w.workspace, selection_epoch=stamp[2])
            token = report["sheet_preview_id"]
            if not live() or gen != generation or row() is not r:
                c._drop_sheet_preview(token)
                return
            open_review(w, expected_token=token)
        except WorkbenchError as exc:
            if live():
                status.setText(str(exc))

    _button(top,"Query","查询",read)
    _button(top,"FromSelection","按当前选区反查",from_selection)
    _button(top,"Pick","画布拾取反查",pick)
    prev = _button(top,"Prev","上一页",lambda: read(max(0,start-_PAGE)))
    nxt = _button(top,"Next","下一页",lambda: read(result["next_offset"]) if result else None)
    locate = _button(top,"Locate","选中该对象",locate_row)
    edit = _button(bar,"RolePreview","准备角色修改…",lambda: stage("role"))
    restore = _button(bar,"Restore","从原件恢复…",lambda: stage("restore"))
    for widget, signal in [(source,source.currentIndexChanged),(digest,digest.textChanged),
                           (proposal,proposal.textChanged),(lookup,lookup.textChanged),(category,category.currentIndexChanged)]:
        signal.connect(invalidate)
    role.currentIndexChanged.connect(update)
    table.itemSelectionChanged.connect(update)
    if saved:
        i = source.findData(saved["sid"])
        source.setCurrentIndex(max(0,i))
        digest.setText(saved["sha"])
        proposal.setPlainText(saved["proposals"])
        lookup.setText(saved["lookup"])
    invalidate()
    dialog.open()
    read()
