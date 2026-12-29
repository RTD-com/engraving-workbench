"""Transient, desktop-confirmed 2D decorative-circle proposals (no plugin loader)."""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError
from .geometry import Circle, combined_bounds
from .industry_circle import circle_pattern
from .industry_routes import industry_routes
from .node_workflow import Ticket


@dataclass(frozen=True)
class CircleTicket(Ticket):
    circles: tuple

    def report(self):
        parameters = json.loads(self.request_json)
        bbox = combined_bounds(e.geometry for e in self.circles)
        return {
            "token": self.token, "industry_preview_id": self.token,
            "document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
            "entity_ids": list(self.ids), "result_ids": list(self.results),
            "requires_local_confirmation": True, "changes_machining": False,
            "preview": {"count": len(self.circles), "boundary_id": self.ids[0],
                        "radius_mm": parameters["radius_mm"], "specification": parameters,
                        "bounds_mm": bbox.as_dict(),
                        "centers_mm": [list(e.geometry.center) for e in self.circles]},
            "scope": "selected_boundary_only", "checks_other_objects": False,
            "rejects_exact_same_layer_duplicates": True,
            "notice": "仅得到二维设计圆。不移动源边界，不避让其他对象，不执行钻孔、路径或行业插件。"
        }


class IndustryCommands:
    def list_industry_routes(self):
        """Read-only product capabilities, independent of current project/selection."""
        return industry_routes()

    def preview_industry_circles(self, entity_ids, specification, selection_epoch, *, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        paths = doc.project_path, doc.source_path
        if (type(entity_ids) is not list or len(entity_ids) != 1 or type(entity_ids[0]) is not str
                or not 1 <= len(entity_ids[0]) <= 128 or type(selection_epoch) is not int):
            raise WorkbenchError("INVALID_ARGUMENT", "请选择一个边界，并提供有序对象 ID 和当前选区版本。")
        ids = tuple(entity_ids)
        if ids != doc.selection or doc.selection_epoch != selection_epoch:
            raise WorkbenchError("STALE_SELECTION", "当前选区或选区版本已变化，请重新选择。")
        if type(specification) is not dict or specification.keys() != {"radius_mm","pitch_mm","anchor_mm","edge_gap_mm"}:
            raise WorkbenchError("INVALID_ARGUMENT", "需要半径、二维中心距、绝对网格锚点与边界净距，不接受额外参数。")
        boundary, = self._entities(doc, entity_ids)
        self._require_editable(doc, [boundary])  # independent new circles go on this very layer
        added = self._calculate(lambda: circle_pattern(boundary, **specification))
        known = {e.id for e in base.entities}
        results = tuple(e.id for e in added)
        if len(results) != len(set(results)) or not known.isdisjoint(results):
            raise WorkbenchError("INVALID_ARGUMENT", "新圆对象 ID 冲突，未改图。")
        footprints = {(tuple(e.geometry.center), e.geometry.radius) for e in added}
        if any(isinstance(e.geometry, Circle) and e.layer.casefold() == boundary.layer.casefold()
               and (tuple(e.geometry.center), e.geometry.radius) in footprints for e in base.entities):
            raise WorkbenchError("DUPLICATE_GEOMETRY", "同层已有完全重合的设计圆；不会再画一份或留下部分结果。")
        encoded = self._calculate(lambda: json.dumps(specification, allow_nan=False, separators=(",", ":")))
        staged = replace(base, entities=base.entities + added)
        self._verify_extent(e.geometry for e in staged.entities)
        t = CircleTicket(doc, base, expected_revision, selection_epoch, ids, *paths, uuid4().hex,
                         monotonic() + 300, staged, results, encoded, added)
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "试算期间上下文已变化，请重试。")
        self._industry_ticket = t
        return t.report()

    def _pending_industry_circles(self, token=None):
        t = self._industry_ticket
        if t is None or (token is not None and t.token != token) or not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "圆阵提案不存在或已过期，请重新选取边界并预览。")
        return t

    def review_industry_circle_preview(self):
        return self._pending_industry_circles().report()

    def _review_industry_circles(self, token):
        return self._pending_industry_circles(token).staged

    def _drop_industry_circles(self, token):
        if self._industry_ticket is not None and self._industry_ticket.token == token:
            self._industry_ticket = None

    def _confirm_industry_circles(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "需要本机已核对的圆阵提案。")
        t = self._pending_industry_circles(token)
        self._drop_industry_circles(token)
        self.document.edit(t.staged)
        self.document.selection = t.results
        self._changed()
        return {**self.guard(), "entity_ids": list(t.results)}
