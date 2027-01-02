"""Project-local, versioned declarations. No cutting defaults, path or device authority."""
from copy import deepcopy
from dataclasses import dataclass, replace
import json
import re
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError
from .geometry import number
from .machining_setup import TOOL_KINDS, normalize_tool


KINDS = ("tool", "material")
TOOL_FIELDS = ("shape", "diameter", "included_angle_deg", "tip_diameter")
MATERIAL_FIELDS = ("max_depth", "max_slot_depth", "lateral_ratio")
LIMIT = 2048  # All revisions, including tombstones, per project.
REV_LIMIT = 99_999


def _key(x):
    if type(x) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", x) is None or ".." in x:
        raise ValueError("库项 ID 应为 1–48 个标识字符，不可包含连续点。")
    return x


def _label(x, *, empty=False):
    if type(x) is not str or len(x) > 96 or (not x and not empty) or x.strip() != x or not all(c.isprintable() for c in x):
        raise ValueError("名称或分类应为无首尾空白的短文本。")
    return x


def _revision(x):
    if type(x) is not int or not 1 <= x <= REV_LIMIT:
        raise ValueError("需要明确的正整数库版本。")
    return x


def _payload(kind, value):
    if type(value) is not dict or set(value) != {"name", "group", "unit", "fields"}:
        raise ValueError("库项须给名称、分类、长度单位与字段。")
    name, group = _label(value["name"]), _label(value["group"], empty=True)
    unit = value["unit"]
    if unit not in ("mm", "in"):
        raise ValueError("长度单位须明确为 mm 或 in。")
    fields = value["fields"]
    allowed = TOOL_FIELDS if kind == "tool" else MATERIAL_FIELDS
    if type(fields) is not dict or not fields.keys() <= set(allowed):
        raise ValueError("字段不属于本库项类型。")
    f = {k: fields.get(k) for k in allowed}
    factor = 1 if unit == "mm" else 25.4
    for k, v in f.items():
        if v is None:
            continue
        if k == "shape":
            if v not in (*TOOL_KINDS, "drill"):
                raise ValueError("刀形须为已支持的显式类型或未知。")
            continue
        n = number(v)
        if k == "included_angle_deg":
            if not 0 < n < 180:
                raise ValueError("刀尖夹角应在 0 和 180 度之间。")
        elif k == "tip_diameter":
            if n < 0:
                raise ValueError("刀尖直径不可为负。")
            number(n * factor)
        else:
            if n <= 0:
                raise ValueError("已填尺寸或比值必须为正。")
            if k != "lateral_ratio":
                number(n * factor)
        f[k] = n
    if kind == "tool":
        if f["shape"] != "v_bit" and any(f[k] is not None for k in ("tip_diameter", "included_angle_deg")):
            raise ValueError("角度和刀尖直径须先声明 V 形刀。")
        if f["tip_diameter"] is not None and f["diameter"] is not None and f["tip_diameter"] >= f["diameter"]:
            raise ValueError("刀尖直径必须小于标称直径。")
    return {"name": name, "group": group, "unit": unit, "fields": f}


@dataclass(frozen=True, slots=True)
class Entry:
    kind: str
    key: str
    version: int
    archived: bool
    payload: str  # canonical immutable JSON, never shared mutable form values

    def wire(self):
        return {"kind": self.kind, "key": self.key, "version": self.version, "archived": self.archived,
                "value": json.loads(self.payload)}

    @property
    def identity(self):
        return f"{self.key}..v{self.version}"


def _entry(kind, key, version, archived, value):
    if kind not in KINDS or type(archived) is not bool:
        raise ValueError("无效的库类或归档标志。")
    value = _payload(kind, value)
    return Entry(kind, _key(key), _revision(version), archived,
                 json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")))


def read_rows(raw):
    if type(raw) is not list or not 1 <= len(raw) <= LIMIT:
        raise ValueError("库项历史为空或超限。")
    result, latest = [], {}
    for row in raw:
        if type(row) is not dict or set(row) != {"kind", "key", "version", "archived", "value"}:
            raise ValueError("库版本记录损坏。")
        e = _entry(**row)
        key = e.kind, e.key.casefold()
        last = latest.get(key)
        if (last and (last.key != e.key or last.archived or e.version != last.version + 1
                      or (e.archived and last.payload != e.payload))) or (not last and (e.version != 1 or e.archived)):
            raise ValueError("库项历史必须连续且不能复用已归档 ID。")
        latest[key] = e
        result.append(e)
    return tuple(result)


def validate(records):
    if type(records) is not tuple or any(type(r) is not Entry for r in records):
        raise ValueError("库记录类型无效。")
    if records and read_rows([r.wire() for r in records]) != records:
        raise ValueError("库记录没有按原生格式规范化。")


def snapshot(e):
    value = e.wire()
    fields = value["value"]["fields"]
    factor = 25.4 if value["value"]["unit"] == "in" else 1
    data = {k + "_mm": None if v is None else number(v * factor)
            for k, v in fields.items() if k in ("diameter", "tip_diameter", "max_depth", "max_slot_depth")}
    value.update(reference_id=e.identity, dimensions_mm=data, setup_tool=None)
    if e.kind == "tool" and not e.archived and fields["shape"] in TOOL_KINDS and data["diameter_mm"] is not None:
        spec = {"tool_id": e.identity, "kind": fields["shape"], "diameter_mm": data["diameter_mm"]}
        if spec["kind"] == "v_bit":
            if fields["included_angle_deg"] is None or data["tip_diameter_mm"] is None:
                return value
            spec.update(included_angle_deg=fields["included_angle_deg"], tip_diameter_mm=data["tip_diameter_mm"])
        value["setup_tool"] = normalize_tool(spec)
    return value


def references(drawing, kind, key, versions):
    """Explicit identifiers only. A stock_id, label or matching dimension is not a reference."""
    ids = {key.casefold(), *(e.identity.casefold() for e in versions)}
    field = "tool_id" if kind == "tool" else "material_id"

    def uses(node):
        if type(node) is dict:
            return any((k == field and type(v) is str and v.casefold() in ids) or uses(v) for k,v in node.items())
        return type(node) is list and any(uses(v) for v in node)

    result = []
    if kind == "material" and drawing.fixture_setup_json is not None:
        pin = json.loads(drawing.fixture_setup_json)["material_ref"]
        if pin is not None and pin.casefold() in ids:
            result.append("fixture-setup")
    saved = (*drawing.cam_operations, drawing.recipe_pair_draft, drawing.recipe_pair_plan,
             drawing.capsule_contour_plan, drawing.convex_line_contour_plan, drawing.split_convex_recipe_pair_plan,
             drawing.rectangle_contour_plan, drawing.r12_trace_plan)
    for record in saved:
        if record is None:
            continue
        encoded = (getattr(record, attr, None) for attr in (
            "settings_json", "machining_setup_json", "declaration_json", "recipe_json", "preset_json"))
        if any(raw and uses(json.loads(raw)) for raw in encoded):
            result.append(record.id)
    return tuple(result)


def plan(drawing, kind, key, action, base_version, value, new_key):
    if kind not in KINDS or action not in ("add", "revise", "copy", "archive"):
        raise ValueError("请选择有效的库类和操作。")
    _key(key)
    rows = drawing.process_catalog
    if len(rows) >= LIMIT:
        raise ValueError("工程库历史已满。")
    versions = [e for e in rows if e.kind == kind and e.key.casefold() == key.casefold()]
    old = versions[-1] if versions else None
    if old and old.key != key:
        raise ValueError("ID 大小写不能与原记录冲突。")
    if action == "add":
        if old or base_version is not None or new_key is not None:
            raise ValueError("ID 已存在，或新建时附带了其他目标。")
        entry = _entry(kind, key, 1, False, value)
    else:
        if not old or old.archived or _revision(base_version) != old.version:
            raise ValueError("目标不存在、已归档或版本已变化。")
        if action == "copy":
            _key(new_key)
            if any(e.kind == kind and e.key.casefold() == new_key.casefold() for e in rows) or value is not None:
                raise ValueError("复制需要未用的新 ID，不接受覆盖参数。")
            entry = _entry(kind, new_key, 1, False, json.loads(old.payload))
        elif action == "revise":
            if new_key is not None:
                raise ValueError("修订不可更换 ID。")
            entry = _entry(kind, key, old.version + 1, False, value)
            if old.payload == entry.payload:
                raise ValueError("修订没有任何变化。")
        else:
            if new_key is not None or value is not None:
                raise ValueError("归档不接受其他参数。")
            used = references(drawing, kind, key, versions)
            if used:
                raise ValueError(f"当前工程有 {len(used)} 条已存工序或工艺记录引用该库项；不可归档。")
            entry = _entry(kind, key, old.version + 1, True, json.loads(old.payload))
    return entry, {"action": action, "before": snapshot(old) if old else None, "after": snapshot(entry),
                   "scope": "project_declarations_only", "machining_approved": False}


class CatalogCommands:
    def query_process_catalog(self, document_id, expected_revision, *, kind=None, key=None, search="",
                              include_history=False, offset=0, limit=32):
        doc = self._write_guard(document_id, expected_revision)
        if (kind not in (None, *KINDS) or type(include_history) is not bool
                or type(search) is not str or len(search) > 96 or (key is not None and type(key) is not str)
                or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "查询条件或分页无效。")
        rows = doc.drawing.process_catalog
        if not include_history:
            latest = {(e.kind, e.key): e for e in rows}
            rows = [e for e in latest.values() if not e.archived]
        found = []
        for e in rows:
            if (kind is None or e.kind == kind) and (key is None or e.key == key):
                v = json.loads(e.payload)
                if any(search.casefold() in s.casefold() for s in (e.key, v["name"], v["group"])):
                    found.append(e)
        return {"document_id": doc.id, "revision": doc.revision, "total": len(found),
                "entries": [snapshot(e) for e in found[offset:offset + limit]], "machining_approved": False}

    def preview_process_catalog(self, kind, key, action, document_id, expected_revision, *,
                                base_version=None, value=None, new_key=None):
        doc = self._write_guard(document_id, expected_revision)
        try:
            entry, report = plan(doc.drawing, kind, key, action, base_version, value, new_key)
        except (ValueError, TypeError, OverflowError) as err:
            raise WorkbenchError("INVALID_CATALOG_CHANGE", str(err)) from err
        token = uuid4().hex
        self._catalog_ticket = (doc, doc.drawing, doc.revision, token, monotonic()+300, entry, report)
        return self._review_catalog(token)

    def _drop_catalog(self, token):
        if self._catalog_ticket and self._catalog_ticket[3] == token:
            self._catalog_ticket = None

    def _review_catalog(self, token):
        t = self._catalog_ticket
        if (t is None or token != t[3] or self.document is not t[0] or self.document.drawing is not t[1]
                or self.document.revision != t[2] or monotonic() > t[4]):
            raise WorkbenchError("STALE_PREVIEW", "库候选不存在或工程已变，请重新预览。")
        return {**deepcopy(t[6]), "catalog_preview_id": t[3], "desktop_confirmation_required": True}

    def _commit_catalog(self, token):
        self._review_catalog(token)
        doc, before, _, _, _, entry, _ = self._catalog_ticket
        doc.edit(replace(before, process_catalog=before.process_catalog+(entry,)))
        self._drop_catalog(token)
        self._changed()
