"""A-218: read-only census of drawing entities and recorded original ordinals.

Never binds by shape, current storage order or proximity. A recorded origin is
not an authenticated outside record. No item confers CAM eligibility, even
when its assigned S11 role agrees with a submitted proposal.
"""

import re

from . import r12_source_index
from .document import CONTOUR_ROLES, WorkbenchError
from .editable_text import EditableText
from .geometry import DesignPoint, geometry_type
from .segments import is_closed

MAX_PAGE = 100
ANNOTATIONS = frozenset(('hold', 'keepout', 'island', 'pocket', 'frame', 'line'))
CATEGORIES = ('all', 'missing', 'modified', 'unchanged', 'current_only', 'unknown',
              'unclassified', 'conflict', 'restricted', 'annotation')
_CONFLICT = frozenset(('ROLE_CONFLICT', 'OPEN_REGION_REVIEW', 'NON_CURVE_ROLE',
                       'REVIEW_ONLY_ROLE_WITH_ACTIVE_ROLE'))


def _invalid(message):
    raise WorkbenchError('INVALID_ARGUMENT', message)


def _binding(index, source_id, digest, proposals):
    explicit = source_id is not None or digest is not None
    if explicit:
        if (type(source_id) is not str or not re.fullmatch(r'[0-9a-f]{32}', source_id)
                or type(digest) is not str or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            _invalid('须同时明确导入实例 ID 和原文件 SHA-256。')
        if index is None or (source_id, digest) != (index.source_id, index.source_sha256):
            raise WorkbenchError('R12_SOURCE_MISMATCH', '提供的来源不是当前工程记录的原序索引。')
    if proposals is None:
        return {}
    if not explicit or type(proposals) is not list or len(proposals) > r12_source_index.MAX_ROWS:
        _invalid('原序标注必须显式绑定原文件和本次导入的实例，并在索引范围内。')
    by_ordinal = {}
    for proposal in proposals:
        if type(proposal) is not dict or proposal.keys() != {'ordinal', 'role'}:
            _invalid('每条原序标注只能包含 ordinal 和 role。')
        ordinal, role = proposal['ordinal'], proposal['role']
        if type(ordinal) is not int or not 1 <= ordinal <= len(index.entries) or ordinal in by_ordinal:
            _invalid('每个标注须对应一个不重复的、已记录的原序号。')
        if role is not None and (type(role) is not str or role not in CONTOUR_ROLES and role not in ANNOTATIONS):
            _invalid('角色须为已知的 S11 角色、只读用途标注，或明确提议清除的 null。')
        by_ordinal[ordinal] = role
    return by_ordinal


def _row(entry, entity, has_index, roles, layers, proposals):
    ordinal = entry.ordinal if entry is not None else None
    has_proposal = ordinal in proposals
    proposal = proposals.get(ordinal)
    annotation = has_proposal and proposal in ANNOTATIONS
    issues = []
    role = layer = closed = kind = None
    if entity is None:
        status = 'missing'
        issues.append('ORIGINAL_OBJECT_MISSING')
    else:
        geom = entity.geometry
        kind = geometry_type(geom)
        closed = None if isinstance(geom, (DesignPoint, EditableText)) else is_closed(geom)
        if entry is None:
            status = 'current_only' if has_index else 'unknown'
        elif r12_source_index.geometry_sha(geom) == entry.geometry_sha256:
            status = 'unchanged'
        else:
            status = 'modified'
            issues.append('ORIGINAL_GEOMETRY_MODIFIED')
        role, layer = roles.get(entity.id), layers.get(entity.layer.casefold())
        if layer is None:
            raise WorkbenchError('INVALID_DRAWING', '当前实体缺少确定的所属图层，不能报告完整清单。')
        if not layer.visible:
            issues.append('LAYER_HIDDEN')
        if layer.locked:
            issues.append('LAYER_LOCKED')
        if role is None:
            issues.append('UNCLASSIFIED_ROLE')
        if has_proposal and not annotation and role is not None and proposal != role:
            issues.append('ROLE_CONFLICT')
        if proposal in ('hold', 'island', 'keepout') and role not in (None, 'ignore'):
            # An explicit protection suggestion plus an active role is a manual
            # review requirement, not an inference that the two are equivalent.
            issues.append('REVIEW_ONLY_ROLE_WITH_ACTIVE_ROLE')
        candidates = (role, proposal) if has_proposal and not annotation else (role,)
        if closed is None and any(r in ('region', 'outline', 'on_line') for r in candidates):
            issues.append('NON_CURVE_ROLE')
        if closed is False and 'region' in candidates:
            # An open member could contribute to a multi-object boundary. This
            # screen does not test a whole region or close an endpoint.
            issues.append('OPEN_REGION_REVIEW')
    if annotation:
        issues.append('SOURCE_ANNOTATION_ONLY')
    return {'ordinal': ordinal, 'original_id': entry.original_id if entry else None,
            'original_type': entry.original_type if entry else None,
            'current_id': entity.id if entity is not None else None, 'geometry_type': kind,
            'geometry_status': status, 'closed': closed, 'current_role': role,
            'role_proposed': has_proposal, 'proposed_role': proposal,
            'layer': layer.name if layer is not None else None,
            'layer_visible': layer.visible if layer is not None else None,
            'layer_locked': layer.locked if layer is not None else None, 'issues': issues}


def review(drawing, *, source_id=None, source_sha256=None, proposals=None, category='all',
           offset=0, limit=50, lookup_id=None, lookup_ordinal=None):
    """Whole-sheet counts with bounded pages; exact lookups never select an entity."""
    if (type(category) is not str or category not in CATEGORIES or type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= MAX_PAGE):
        _invalid('整图清单的分类或分页无效。')
    lookup = lookup_id is not None or lookup_ordinal is not None
    if lookup and (category != 'all' or offset != 0 or lookup_id is not None and lookup_ordinal is not None):
        _invalid('单项定位须只给一个稳定 ID 或一个原序号，不同时使用分页偏移或分类。')
    if lookup_id is not None and (type(lookup_id) is not str or not 1 <= len(lookup_id) <= 128
                                  or not lookup_id.isprintable() or not lookup_id.strip()):
        _invalid('请输入有效的稳定 ID。')
    if lookup_ordinal is not None and (type(lookup_ordinal) is not int or not 1 <= lookup_ordinal <= r12_source_index.MAX_ROWS):
        _invalid('请输入有效的原索引正整数序号。')
    index = drawing.r12_source_index
    if index is not None:
        try:
            r12_source_index.validate(drawing)
        except ValueError as exc:
            raise WorkbenchError('INVALID_DRAWING', '原序索引与工程不一致，不能给出缺件结论。') from exc
    by_ordinal = _binding(index, source_id, source_sha256, proposals)
    live = {e.id: e for e in drawing.entities}
    roles = dict(drawing.contour_roles)
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    if (len(live) != len(drawing.entities) or len(roles) != len(drawing.contour_roles)
            or len(layers) != len(drawing.layers) or not roles.keys() <= live.keys()):
        raise WorkbenchError('INVALID_DRAWING', '对象、角色或图层关联不唯一，无法可靠定位。')

    def pairs():
        if index is not None:
            for entry in index.entries:
                yield entry, live.pop(entry.original_id, None)
        # Every unmatched current entity is listed even if its geometry is
        # byte-for-byte equal to a missing original. No guesses or repairs.
        for key in sorted(live):
            yield None, live[key]

    counts = dict.fromkeys(CATEGORIES, 0)
    rows = []
    total = 0
    for entry, entity in pairs():
        row = _row(entry, entity, index is not None, roles, layers, by_ordinal)
        issues = row['issues']
        tags = {'all', row['geometry_status']}
        if 'UNCLASSIFIED_ROLE' in issues:
            tags.add('unclassified')
        if _CONFLICT.intersection(issues):
            tags.add('conflict')
        if 'LAYER_HIDDEN' in issues or 'LAYER_LOCKED' in issues:
            tags.add('restricted')
        if 'SOURCE_ANNOTATION_ONLY' in issues:
            tags.add('annotation')
        for tag in tags:
            counts[tag] += 1
        if (category not in tags or lookup_ordinal is not None and row['ordinal'] != lookup_ordinal
                or lookup_id is not None and lookup_id not in (row['original_id'], row['current_id'])):
            continue
        if offset <= total < offset + limit:
            rows.append(row)
        total += 1
    return {'scope': 'sheet_inventory', 'read_only': True, 'can_apply': False, 'can_output': False,
            'source_status': 'recorded' if index is not None else 'unknown',
            'source_id': index.source_id if index is not None else None,
            'source_sha256': index.source_sha256 if index is not None else None,
            'missing_determinable': index is not None, 'authenticated': False,
            'category': category, 'counts': counts, 'total': total, 'offset': offset, 'limit': limit,
            'next_offset': offset + len(rows) if offset + len(rows) < total else None, 'rows': rows}
