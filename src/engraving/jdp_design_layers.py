"""Read only the selected address in the proven design tree, never a machining path."""

from .document import WorkbenchError
from .geometry import geometry_dict, geometry_type
from .jdp import _COMPOSITE_KIND, _ROUND_KIND, _inspect_curve_object, _load, _object
from .jdp_sections import (
    _GROUP, _MAX_GROUP_DEPTH, _PATH, _RELIEF, _sections, _snapshot, _source_digest,
    _validate_layer_selection, JDP_PAGE_INDEX,
)

_ROLES = {_GROUP: "group", _COMPOSITE_KIND: "composite", _ROUND_KIND: "round",
          _RELIEF: "relief_reference", _PATH: "stored_path_reference"}


def _row(record, address):
    return {"index_path": list(address), "role": _ROLES[record.kind], "kind": record.kind,
            "object_offset": record.start, "end_exclusive": record.end, "child_count": len(record.children)}


def _issue(error):
    return {"code": error.code, "message": str(error), "issue_offset": getattr(error, "offset", None),
            "segment_type": getattr(error, "segment_type", None)}


def _window(rows, offset, limit, encode):
    following = min(len(rows), offset + limit)
    return {"total": len(rows), "offset": offset, "next_offset": following if following < len(rows) else None,
            "rows": [encode(i, rows[i]) for i in range(offset, following)]}


def review(path, layer_name, index_path, expected, offset, limit):
    if layer_name is None:
        if index_path is not None:
            raise WorkbenchError("INVALID_ARGUMENT", "定位对象前需先选择图层。")
        if expected is not None:
            _validate_layer_selection("_", expected)
        if offset and expected is None:
            raise WorkbenchError("INVALID_ARGUMENT", "翻页时须带上首页的来源摘要。")
    else:
        _validate_layer_selection(layer_name, expected)
    if index_path is not None and (
            type(index_path) not in (list, tuple) or len(index_path) > _MAX_GROUP_DEPTH + 1
            or any(type(i) is not int or not 0 <= i <= JDP_PAGE_INDEX for i in index_path)):
        raise WorkbenchError("INVALID_ARGUMENT", "组内地址必须是有界的零基整数序号列表。")
    address = tuple(index_path or ())

    def read(mapped):
        data = _snapshot(mapped)
        digest = _source_digest(data, expected)
        idx = _sections(data)  # never trust a selector to jump through an unframed parent
        report = {"format": "JDP", "jdp_version": "0x5021", "source_sha256": digest, "units": "mm",
                  "changes_project": False, "validates_whole_design": False}
        if layer_name is None:
            def layer_row(i, row):
                name, _, layer, records = row
                return {"layer": name, "visible": layer.visible, "locked": layer.locked,
                        "top_level_objects": len(records)}
            return {**report, "scope": "design_layer_catalog", **_window(idx.layers, offset, limit, layer_row)}
        frame = next((row for row in idx.layers if row[0] == layer_name), None)
        if frame is None:
            raise WorkbenchError("LAYER_NOT_FOUND", "没有同名目录图层，不能近似匹配。")
        name, color, _, records = frame
        report.update(layer=name, index_path=list(address))
        record = None
        for i in address:
            if record is not None and record.kind != _GROUP:
                raise WorkbenchError("INVALID_ARGUMENT", "只能沿分组进入子记录。")
            if i >= len(records):
                raise WorkbenchError("OBJECT_NOT_FOUND", "指定层或组内无此记录序号。")
            record = records[i]
            records = record.children
        if record is None or record.kind == _GROUP:
            return {**report, "scope": "design_record_list",
                    **_window(records, offset, limit, lambda i, r: _row(r, (*address, i)))}
        report.update(scope="design_record_detail", record=_row(record, address))
        if record.kind in (_RELIEF, _PATH):
            if offset:
                raise WorkbenchError("INVALID_ARGUMENT", "参考记录没有可在此翻页的二维子段。")
            return {**report, "reference_only": True, "design_importable": False}
        try:
            entity, _, _ = _object(data, record.start, record.end, name, color)
        except WorkbenchError as error:
            report.update(design_importable=False, issue=_issue(error))
        else:
            report.update(design_importable=True, geometry_type=geometry_type(entity.geometry))
            if record.kind == _ROUND_KIND:
                report["geometry"] = geometry_dict(entity.geometry)
        if record.kind == _ROUND_KIND:
            if offset:
                raise WorkbenchError("INVALID_ARGUMENT", "圆形记录不是分段页。")
            return report
        try:
            curve, _ = _inspect_curve_object(data, record.start, record.end, allow_linear_arcs=True)
        except WorkbenchError as error:
            # A validated outer frame is not proof of the next segment's boundary.
            return {**report, "segment_details_available": False, "segment_issue": _issue(error)}
        return {**report, "closed": curve["closed"], "curve_semantics": curve["curve_semantics"],
                "segment_details_available": True,
                **_window(curve["segments"], offset, limit, lambda i, row: {"segment_index": i, **row})}

    return _load(path, None, read)
