"""Whole-sheet design review and local-only transactions. No toolpath, export or machining authority."""
from dataclasses import dataclass
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from . import edit_transaction, sheet_inventory, sheet_restore
from .document import CONTOUR_ROLES, WorkbenchError
from .geometry import geometry_type
from .node_workflow import Ticket


@dataclass(frozen=True)
class SheetTicket(Ticket):
    witness: object
    workspace: Path | None

    def report(self):
        return {
            "document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
            "sheet_preview_id": self.token, "requires_local_confirmation": True, "applied": False,
            "changes_machining": False, "writes_files": False, **json.loads(self.request_json),
        }


class SheetCommands:
    def review_sheet_inventory(self, document_id, expected_revision, *, source_id=None, source_sha256=None,
                              proposals=None, category="all", offset=0, limit=50, lookup_id=None, lookup_ordinal=None):
        doc = self._write_guard(document_id, expected_revision)
        base, epoch = doc.drawing, doc.selection_epoch
        result = sheet_inventory.review(base, source_id=source_id, source_sha256=source_sha256, proposals=proposals,
                                        category=category, offset=offset, limit=limit, lookup_id=lookup_id,
                                        lookup_ordinal=lookup_ordinal)
        if self.document is not doc or doc.drawing is not base or doc.revision != expected_revision or doc.selection_epoch != epoch:
            raise WorkbenchError("STALE_DOCUMENT", "核对期间工程或选区已变化；请重新读取整图清单。")
        return {**result, "document_id": doc.id, "revision": doc.revision, "selection_epoch": epoch}

    def _sheet_begin(self, document_id, revision, epoch):
        doc = self._write_guard(document_id, revision)
        if type(epoch) is not int or epoch != doc.selection_epoch:
            raise WorkbenchError("STALE_SELECTION", "请重新核对当前选区及选区代数。")
        self._drop_sheet_preview()
        return doc, doc.drawing, doc.selection, doc.project_path, doc.source_path, self._sheet_generation

    def _sheet_issue(self, context, revision, epoch, drawing, results, report, *, witness=None, workspace=None):
        doc, base, selection, project, source, generation = context
        t = SheetTicket(doc, base, revision, epoch, selection, project, source, uuid4().hex, monotonic() + 300,
                        drawing, tuple(results), json.dumps(report, ensure_ascii=False, allow_nan=False),
                        witness, workspace)
        if not t.current(self.document) or generation != self._sheet_generation:
            raise WorkbenchError("STALE_PREVIEW", "核对期间来源、工程、选区或提案已变化；没有建立新票据。")
        self._sheet_ticket = t
        return t.report()

    def preview_sheet_restore(self, document_id, expected_revision, *, workspace, source_id, source_sha256,
                              source_path, ordinals, selection_epoch):
        ctx = self._sheet_begin(document_id, expected_revision, selection_epoch)
        root = sheet_restore.resolve_workspace(Path(workspace))
        result = sheet_restore.stage(ctx[1], workspace=root, filename=source_path, source_id=source_id,
                                     source_sha256=source_sha256, ordinals=ordinals)
        rows = [dict(ordinal=r["ordinal"], current_id=None, original_id=r["entity_id"],
                     result_id=r["entity_id"], geometry_type=r["geometry_type"], layer=r["layer"],
                     before_role=None, after_role=None) for r in result.rows]
        return self._sheet_issue(ctx, expected_revision, selection_epoch, result.staged, result.restored_ids,
                                 dict(action="restore", rows=rows, source_id=source_id, source_sha256=source_sha256,
                                      notice="按原序恢复确切的二维几何，不恢复角色、组或工序。"),
                                 witness=result.witness, workspace=root)

    def preview_sheet_role_resolution(self, document_id, expected_revision, *, expected_role, role,
                                      selection_epoch, ordinal=None, entity_id=None, source_id=None, source_sha256=None):
        ctx = self._sheet_begin(document_id, expected_revision, selection_epoch)
        doc, drawing, selected = ctx[:3]
        if ((role is not None and (type(role) is not str or role not in CONTOUR_ROLES)) or
                (expected_role is not None and (type(expected_role) is not str or expected_role not in CONTOUR_ROLES))):
            raise WorkbenchError("INVALID_ARGUMENT", "只接受明确 S11 角色或 null；外部加工草案不能直接应用。")
        if (ordinal is None) == (entity_id is None):
            raise WorkbenchError("INVALID_ARGUMENT", "须指定一个原序号或一个当前稳定 ID，不能同时指定。")
        if ordinal is not None and (source_id is None or source_sha256 is None):
            raise WorkbenchError("INVALID_ARGUMENT", "按原序修改须核对原文件摘要和导入实例。")
        rows = self.review_sheet_inventory(document_id, expected_revision, lookup_ordinal=ordinal, lookup_id=entity_id,
                                           source_id=source_id, source_sha256=source_sha256)["rows"]
        if len(rows) != 1 or rows[0]["current_id"] is None:
            raise WorkbenchError("ORIGINAL_OBJECT_MISSING", "此条目没有可复核的当前对象。")
        row = rows[0]
        key = row["current_id"]
        if row["ordinal"] is not None and (ordinal is None or row["geometry_status"] != "unchanged"):
            raise WorkbenchError("R12_ROLE_REVIEW_BLOCKED", "有原序的对象须按原序及未改动几何核对，不能用 ID 绕过。")
        if selected != (key,):
            raise WorkbenchError("STALE_SELECTION", "须先在当前画布明确单选这一对象；查看清单不等于选中。")
        current = dict(drawing.contour_roles).get(key)
        if current != expected_role:
            raise WorkbenchError("ROLE_MISMATCH", "原角色已变或预期不符，未准备修改。")
        if role == current:
            raise WorkbenchError("NO_ROLE_CHANGE", "此角色未变化，没有可确认的编辑。")
        item, = self._entities(doc, [key])
        self._require_editable(doc, [item])
        if role in ("region", "outline"):
            topology = self.review_design_region([key], selection_epoch, document_id=document_id,
                                                 expected_revision=expected_revision)
            if not topology["valid"]:
                raise WorkbenchError("INVALID_REGION", "单件边界没有通过区域诊断；不自动补线、闭合或改变角色。")
        if role == "on_line" and geometry_type(item.geometry) not in ("LINE","ARC","CIRCLE","POLYLINE","BEZIERPATH","CURVECHAIN","ELLIPSE"):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "此对象不是可识别的二维曲线，不将其归为沿线。")
        step = edit_transaction.parameters([{"operation": "set_contour_roles", "assignments": [
            {"entity_id": key, "role": role}]}])
        review = self._build_edit_transaction(drawing, step, document_id, expected_revision, selection_epoch)
        report = dict(action="role", rows=[dict(ordinal=ordinal, original_id=row["original_id"], current_id=key,
                                               result_id=key, geometry_type=geometry_type(item.geometry),
                                               layer=item.layer, before_role=current, after_role=role)],
                      source_id=source_id, source_sha256=source_sha256,
                      newly_stale_operation_count=len(review.report.get("newly_stale_operations", ())),
                      newly_stale_plan_count=len(review.report.get("newly_stale_project_plans", ())),
                      notice="只改显式核定的设计角色。这不是刀具分配、排除区验证或加工授权。")
        return self._sheet_issue(ctx, expected_revision, selection_epoch, review.drawing, [key], report)

    def _sheet_pending(self, token=None):
        t = self._sheet_ticket
        if t is None or not t.current(self.document) or (token is not None and t.token != token):
            raise WorkbenchError("STALE_PREVIEW", "整图提案无效或已过期，请重新复核。")
        return t

    def _drop_sheet_preview(self, token=None):
        if token is None or (self._sheet_ticket is not None and self._sheet_ticket.token == token):
            self._sheet_ticket = None
            self._sheet_generation += 1

    def review_sheet_preview(self):
        return self._sheet_pending().report()

    def _review_sheet_preview(self, token):
        if not token:
            raise WorkbenchError("STALE_PREVIEW", "未提供整图提案。")
        return self._sheet_pending(token).staged

    def _confirm_sheet_preview(self, token, *, workspace):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "需本机已核对的整图提案。")
        t = self._sheet_pending(token)
        try:
            if t.witness is not None:
                if sheet_restore.resolve_workspace(Path(workspace)) != t.workspace:
                    raise WorkbenchError("STALE_PREVIEW", "工作区已切换，请重新核对原文件。")
                t.witness.check_current(t.workspace)
            self._sheet_pending(token)
        except Exception:
            self._drop_sheet_preview(token)
            raise
        self._drop_sheet_preview(token)
        t.doc.edit(t.staged)
        self._changed()
        return {**self.guard(), "entity_ids": list(t.results), "applied": True,
                "changes_machining": False}
