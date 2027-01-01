"""Read only the current membership retained by explicitly tagged JDP source rows."""

import re

from .document import WorkbenchError
from .geometry import geometry_type


def _summary(source):
    return {"source_id": source.id, "kind": source.kind, "source_unit": source.source_unit,
            "unit_basis": source.unit_basis, "to_project_mm": list(source.to_project_mm),
            "current_member_count": len(source.entity_ids)}


def inspect(drawing, source_id, offset, limit, page_limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= page_limit:
        raise WorkbenchError("INVALID_ARGUMENT", f"分页起点须为非负整数，每页 1 至 {page_limit} 项。")
    if source_id is not None and (type(source_id) is not str or not 1 <= len(source_id) <= 128):
        raise WorkbenchError("INVALID_ARGUMENT", "须指定工程记录中的完整 JDP 导入实例 ID。")

    # None denotes not recorded for this import instance, never zero/excluded/verified.
    result = {"scope": "project_recorded_jdp_membership", "offset": offset,
              "history": {"status": "not_recorded_in_source_row", "original_file_identity": None,
                          "import_mode": None, "original_member_count": None,
                          "omitted_relief_count": None, "omitted_recorded_path_count": None}}
    if source_id is None:
        sources = [s for s in drawing.sources if s.kind == "jdp"]
        total = len(sources)
        result["sources"] = [_summary(s) for s in sources[offset:offset + limit]]
    else:
        source = next((s for s in drawing.sources if s.kind == "jdp" and s.id == source_id), None)
        if source is None:
            raise WorkbenchError("UNKNOWN_JDP_SOURCE", "当前工程没有这个明确标为 JDP 的导入实例。")
        result["source"] = _summary(source)
        # The new design-only importer saves its content digest in a reserved source id.
        # Only describe a recorded identity, not independent proof that this file is authentic.
        match = re.fullmatch(r"jdp\.([a-f0-9]{64})",source.id)
        if match:
            result["history"].update(status="recorded_design_bundle_identity",original_file_identity=match[1],
                                     import_mode="supported_design_bundle")
        total = len(source.entity_ids)
        page = source.entity_ids[offset:offset + limit]
        wanted = set(page)
        by_id, groups = {}, {}
        if wanted:
            by_id = {e.id: e for e in drawing.entities if e.id in wanted}
            for group in drawing.groups:
                for key in group.entity_ids:
                    if key in wanted:
                        groups[key] = {"id": group.id, "name": group.name, "parent_id": group.parent_id}
        if set(by_id) != wanted:
            raise WorkbenchError("INVALID_PROJECT_METADATA", "来源成员未能绑定到当前实体，不返回部分结果。")
        result["members"] = [{"entity_id": key, "type": geometry_type(by_id[key].geometry),
                              "layer": by_id[key].layer, "current_direct_group": groups.get(key)}
                             for key in page]
    return {**result, "total": total, "next_offset": offset + limit if offset + limit < total else None}
