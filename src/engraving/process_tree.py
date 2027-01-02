"""A404: organize real saved offline operations. Never store cached cutter motion."""
from copy import deepcopy
from dataclasses import replace
from time import monotonic
from uuid import uuid4

from .document import (CamOperation, KeepoutReliefOperation, LReliefOperation, ReliefOperation,
                       RoughBallReliefOperation, TwoToolReliefOperation, WorkbenchError)


JOB_REVIEW = {"declared_drill":"point_job_review","declared_contour":"contour_job_review",
              "declared_region":"region_job_review"}


def group_name(name):
    if (type(name) is not str or not 1 <= len(name) <= 80 or name != name.strip()
            or not name.isprintable()):
        raise ValueError("工序组名须为 1–80 个可显示字符，首尾不含空格。")
    return name


def read_groups(mapping):
    if type(mapping) is not dict or not 1 <= len(mapping) <= 100:
        raise ValueError("工序分组表为空或超过工程上限。")
    for key, val in mapping.items():
        if type(key) is not str or not 1 <= len(key) <= 128:
            raise ValueError("工序分组表的引用无效。")
        group_name(val)
    return mapping


def selected(ids, by_id):
    if (type(ids) is not list or not 1 <= len(ids) <= len(by_id)
            or any(type(k) is not str or k not in by_id for k in ids) or len(set(ids)) != len(ids)):
        raise ValueError("请选择一组存在且不重复的工序 ID。")
    return set(ids)


class ProcessTreeCommands:
    def read_process_review(self, operation_id, request, document_id, expected_revision):
        from .process_review import review
        return review(self,operation_id,request,document_id,expected_revision)

    def read_surface_paths(self, specification, document_id, expected_revision):
        from .surface_paths import build
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        result = self._calculate(lambda: build(drawing, specification))
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "计算中工程发生变化，请重新复核。")
        return result | {"document_id": document_id, "revision": expected_revision}

    def read_corner_rest(self, operation_id, finish_tool_ref, document_id, expected_revision):
        from .rest_cleanup import corner_review
        return corner_review(self, operation_id, finish_tool_ref, document_id, expected_revision)

    def read_relief_rest(self, operation_id, ball_tool_ref, nx, ny, stepover_mm, max_span_mm,
                         safety_z_mm, document_id, expected_revision, *, offset=0, limit=40, model_hash=None):
        from .rest_cleanup import relief_review
        return relief_review(self, operation_id, ball_tool_ref, nx, ny, stepover_mm, max_span_mm,
                             safety_z_mm, document_id, expected_revision, offset, limit, model_hash)

    def read_relief_finish_zones(self, operation_id, ball_tool_ref, stepover_mm, max_span_mm, safety_z_mm,
                                 zone, grade_threshold, document_id, expected_revision, *, offset=0, limit=40,
                                 model_hash=None):
        from .relief_finish_zones import review
        return review(self,operation_id,ball_tool_ref,stepover_mm,max_span_mm,safety_z_mm,zone,grade_threshold,
                      document_id,expected_revision,offset,limit,model_hash)

    def read_relief_rough_stock(self, operation_id, nx, ny, view, document_id, expected_revision, *,
                                offset=0, limit=40, model_hash=None):
        from .relief_rough_stock import review
        return review(self,operation_id,nx,ny,view,document_id,expected_revision,offset,limit,model_hash)

    def read_process_sequence(self, operation_ids, links, document_id, expected_revision, *,
                              offset=0, limit=40, sequence_hash=None):
        from .process_sequence import review
        return review(self, operation_ids, links, document_id, expected_revision, offset, limit, sequence_hash)

    def read_process_tree(self, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        result = self.cam_list(document_id)
        rows = []
        for rank, (op, info) in enumerate(zip(doc.drawing.cam_operations, result["operations"], strict=True), 1):
            status = ("disabled" if not op.enabled else "stale" if info["stale"]
                      else "unknown" if info["dependency_status"] != "current" else "current")
            rows.append({"operation_id":op.id, "order":rank, "group":op.process_group, "kind":info["kind"],
                         "enabled":op.enabled, "state":status, "stale":info["stale"],
                         "reasons":info["stale_reasons"], "dependency_status":info["dependency_status"],
                         "source_ids":info["entity_ids"] if isinstance(op,CamOperation) else [op.grid_id],
                         "fixture_dependency":("bound_to_a403" if info["parameters"].get("mode") in JOB_REVIEW else "not_bound_to_a403"),
                         "settings":info["parameters"]})
        return {"document_id":document_id, "revision":expected_revision, "operations":rows,
                "fixture_dependency":("per_operation" if any(r["fixture_dependency"] == "bound_to_a403" for r in rows) else "not_bound_to_a403"), "fixture_probe_inherited":False,
                "machine_output_allowed":False, "machining_approved":False}

    def _tree_refresh(self, doc, op):
        # Use the native per-kind solver and its complete source identity. Never read a saved path.
        if type(op) is CamOperation:
            _, actual, source, dependency, report = self._cam_refresh(op.id, doc.id, doc.revision)
            return replace(actual, source_hash=source, dependency_hash=dependency), report["refresh_hash"]
        if type(op) in (ReliefOperation,LReliefOperation,KeepoutReliefOperation):
            _, _, updated, _, _, digest = self._refresh_saved_relief(
                op.id, None, doc.id, doc.revision, expected_type=type(op))
            return updated, digest
        if type(op) is TwoToolReliefOperation:
            _, updated, _, _, digest = self._refresh_saved_two_tool_relief(op.id, doc.id, doc.revision)
            return updated, digest
        if type(op) is RoughBallReliefOperation:
            _, updated, _, snap = self._refresh_saved_rough_ball_relief(op.id, doc.id, doc.revision)
            return updated, snap.plan_hash
        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE","未知工序不得使用其他类型的结果。")

    def preview_process_tree(self, specification, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        before = drawing.cam_operations
        by_id = {op.id:op for op in before}
        guard = dict(document_id=document_id, expected_revision=expected_revision)
        if type(specification) is not dict or type(specification.get("action")) is not str:
            raise WorkbenchError("INVALID_ARGUMENT","工艺树操作必须明确指定 action。")
        action = specification["action"]
        fields = {"group":{"action","ids","group"}, "enable":{"action","ids","enabled"}, "order":{"action","ids"},
                  "refresh":{"action","operation_id"}, "create_planar":{"action","entity_ids","parameters"}}
        if action not in fields or specification.keys() != fields[action]:
            raise WorkbenchError("INVALID_ARGUMENT","操作或字段不受支持；不忽略附加参数。")
        ids = specification.get("ids")
        ops, digest, create = before, None, None
        try:
            if action in ("group","order","enable"):
                targets = selected(ids, by_id)
                if action == "group":
                    name = specification["group"]
                    if name is not None:
                        group_name(name)
                    # A label change alone never changes actual ordering.
                    ops = tuple(replace(op,process_group=name) if op.id in targets else op for op in before)
                elif action == "enable":
                    enabled = specification["enabled"]
                    if type(enabled) is not bool:
                        raise ValueError("明确指定是否启用；启停不等于显隐。")
                    ops = tuple(replace(op,enabled=enabled) if op.id in targets else op for op in before)
                else:
                    if len(ids) != len(before):
                        raise ValueError("顺序须列出全部工序，各一次。")
                    ops = tuple(by_id[k] for k in ids)
            elif action == "refresh":
                key = specification["operation_id"]
                if type(key) is not str or key not in by_id:
                    raise ValueError("重算需要现有工序的完整 ID。")
                updated, digest = self._tree_refresh(doc,by_id[key])
                ops = tuple(updated if op.id == key else op for op in before)
            else:
                from .commands import MAX_SAVED_CAM_OPERATIONS
                if len(before) >= MAX_SAVED_CAM_OPERATIONS:
                    raise ValueError("工程工序数量已达上限。")
                entities, parameters = specification["entity_ids"], specification["parameters"]
                if type(entities) is not list or type(parameters) is not dict or not entities:
                    raise ValueError("新二维工序需要源对象 ID 和明确的离线参数。")
                if "work_origin_mm" not in parameters:
                    raise ValueError("请明确给出工件原点（mm），不能猜测现场基准。")
                report = self.cam_preview(entities, parameters, **guard)
                digest = report["plan_hash"]
                create = (deepcopy(entities),deepcopy(parameters),digest,uuid4().hex)
        except (ValueError, TypeError, OverflowError) as e:
            raise WorkbenchError("INVALID_OPERATION_TREE", str(e)) from e
        if self._write_guard(**guard) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT","工序预览期间工程发生变化。")
        def outline(rows):
            return [{"id":op.id,"group":op.process_group,"enabled":op.enabled} for op in rows]
        summary = {"action":action,"request":deepcopy(specification),"calculation_hash":digest,
                   "before":outline(before),"after":outline(ops),"pending_new_operation":create is not None,
                   "would_change":create is not None or before != ops,
                   "machine_output_allowed":False,"machining_approved":False}
        if action == "refresh":
            old = by_id[key]
            info = (self._cam_entry(doc,old) if type(old) is CamOperation else self._relief_entry(doc,old))[0]
            summary.update(source_ids=info.get("entity_ids",[info.get("grid_id")]), settings=info["parameters"],
                           previous_stale=info["stale"], previous_reasons=info["stale_reasons"],
                           previous_dependency_status=info["dependency_status"],
                           old_source=old.source_hash, new_source=updated.source_hash)
        if action == "create_planar":
            key_review = JOB_REVIEW.get(parameters.get("mode"))
            if key_review:
                summary[key_review] = deepcopy(report[key_review])
        if action == "refresh" and type(old) is CamOperation:
            key_review = JOB_REVIEW.get(info["parameters"].get("mode"))
            if key_review:
                summary[key_review] = self.cam_preview(list(old.entity_ids), info["parameters"], **guard)[key_review]
        ident = uuid4().hex
        self._tree_ticket = (doc,drawing,expected_revision,ident,monotonic()+300,ops,create,summary)
        return self._review_tree(ident)

    def _review_tree(self, ident):
        t = self._tree_ticket
        if (not t or t[3] != ident or self.document is not t[0] or self.document.drawing is not t[1]
                or self.document.revision != t[2] or monotonic() >= t[4]):
            raise WorkbenchError("STALE_PREVIEW","工艺树候选过期或已被替换。")
        return {**deepcopy(t[7]), "tree_preview_id":ident, "desktop_confirmation_required":True}

    def _drop_tree(self, ident):
        if self._tree_ticket and self._tree_ticket[3] == ident:
            self._tree_ticket = None

    def _commit_tree(self, ident):
        self._review_tree(ident)
        doc, drawing, revision, _, _, ops, create, _ = self._tree_ticket
        if create is not None:
            ids, params, digest, req = create
            outcome = (self._store_planar_preview if params.get("mode") in JOB_REVIEW else self.cam_commit)(
                ids, params, doc.id, revision, digest, req)
        else:
            if ops != drawing.cam_operations:
                doc.edit(replace(drawing,cam_operations=ops))
                self._changed()
            outcome = {"revision":doc.revision,"changed":ops != drawing.cam_operations}
        self._drop_tree(ident)
        return outcome
