"""A403: declared workholding and right-handed frame transforms, never device authority."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
import json
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError
from .geometry import number
from .machining_setup import _checked

FRAMES = ("model_to_work", "stock_to_work", "work_to_device")
KEYS = (*FRAMES, "stock_bounds", "device_bounds", "clamps_stock", "material_ref")
LIMIT = 128


def blank():
    return {"unit": "mm", **dict.fromkeys(KEYS)}


def vec(v, n):
    if type(v) is not list or len(v) != n or any(type(x) not in (float, int) for x in v):
        raise ValueError(f"需要 {n} 个有限毫米坐标。")
    return [_checked(number(x), Fraction(x)) for x in v]


def box(v):
    lohi = vec(v, 6)
    if any(a >= b for a, b in zip(lohi[:3], lohi[3:])):
        raise ValueError("装夹范围须为 XYZ 最小值后接 XYZ 最大值，并有正体积。")
    return lohi


def normalized(raw, catalog):
    if type(raw) is not dict or set(raw) != {"unit", *KEYS} or raw["unit"] != "mm":
        raise ValueError("请明确给出单位 mm 及所有装夹字段；未知填 null。")
    d = blank()
    for key in FRAMES:
        p = raw[key]
        if p is None:
            continue
        if (type(p) is not dict or set(p) != {"offset", "turn", "flip_x", "flip_confirmed"}
                or type(p["turn"]) is not int or p["turn"] not in (0, 90, 180, 270)
                or type(p["flip_x"]) is not bool or type(p["flip_confirmed"]) is not bool
                or p["flip_confirmed"] and not p["flip_x"]):
            raise ValueError("每个变换须给明确平移、四分之一转角、是否绕 X 翻面及翻面确认。")
        d[key] = dict(offset=vec(p["offset"], 3), turn=p["turn"], flip_x=p["flip_x"],
                      flip_confirmed=p["flip_confirmed"])
    for key in ("stock_bounds", "device_bounds"):
        if raw[key] is not None:
            d[key] = box(raw[key])
    clamps = raw["clamps_stock"]
    if clamps is not None:
        if type(clamps) is not list or len(clamps) > 64:
            raise ValueError("装夹禁入盒最多 64 个；未声明填 null，而非空列表。")
        d["clamps_stock"] = [box(v) for v in clamps]
    ref = raw["material_ref"]
    if ref is not None:
        pinned = next((r for r in catalog if r.kind == "material" and r.identity == ref and not r.archived), None)
        if pinned is None or any(r.kind == "material" and r.key == pinned.key and r.archived for r in catalog):
            raise ValueError("材料库引用不存在或已归档，请指定确切版本。")
        d["material_ref"] = ref
    return d


def encode(raw, catalog):
    return json.dumps(normalized(raw, catalog), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _turn(pt, q):
    x, y, z = pt
    return ((x, y, z), (-y, x, z), (-x, -y, z), (y, -x, z))[(q // 90) % 4]


def _flip(pt, yes):
    x, y, z = pt
    return (x, -y, -z) if yes else pt


def _move(pt, pose, inverse=False):
    if pt is None or pose is None or pose["flip_x"] and not pose["flip_confirmed"]:
        return None
    delta = tuple(map(Fraction, pose["offset"]))
    if inverse:
        return _flip(_turn(tuple(x - d for x, d in zip(pt, delta)), -pose["turn"]), pose["flip_x"])
    return tuple(x + d for x, d in zip(_turn(_flip(pt, pose["flip_x"]), pose["turn"]), delta))


def _touches(a, b, bounds):
    """Exact closed-box segment clipping (including point samples and tangencies)."""
    t0, t1 = Fraction(0), Fraction(1)
    for x, y, low, high in zip(a, b, bounds[:3], bounds[3:]):
        low, high = Fraction(low), Fraction(high)
        if x == y:
            if not low <= x <= high:
                return False
            continue
        start, end = sorted(((low - x)/(y - x), (high - x)/(y - x)))
        t0, t1 = max(start, t0), min(end, t1)
        if t0 > t1:
            return False
    return True


def probe(d, points):
    if points is None:
        points = []
    if type(points) is not list or len(points) > LIMIT:
        raise ValueError("离线检查最多支持 128 个有序的模型点。")
    pts = [tuple(map(Fraction, vec(v, 3))) for v in points]
    issues = []
    for k in (*FRAMES, "stock_bounds", "device_bounds", "clamps_stock"):
        if d[k] is None:
            issues.append({"type":"missing", "field":k})
        elif k in FRAMES and d[k]["flip_x"] and not d[k]["flip_confirmed"]:
            issues.append({"type":"flip_not_confirmed", "field":k})
    if not pts:
        issues.append({"type":"no_probe_points"})
    rows, prev = [], None
    for i, m in enumerate(pts):
        w = _move(m, d["model_to_work"])
        s = _move(w, d["stock_to_work"], inverse=True)
        e = _move(w, d["work_to_device"])
        for k, value, bounds in (("stock", s, d["stock_bounds"]), ("device", e, d["device_bounds"])):
            if value is not None and bounds is not None and not all(
                lo <= n <= hi for n, lo, hi in zip(value, bounds[:3], bounds[3:])):
                issues.append({"type":"outside", "frame":k, "point":i})
        if s is not None and d["clamps_stock"] is not None:
            hits = [j for j, bounds in enumerate(d["clamps_stock"])
                    if _touches(prev if prev is not None else s, s, bounds)]
            if hits:
                issues.append({"type":"clamp_contact", "segment":[max(0, i-1), i], "clamps":hits})
        prev = s
        rows.append({k: None if v is None else [_checked(float(n), n) for n in v]
                     for k, v in (("model", m), ("work", w), ("stock", s), ("device", e))})
    return {"frames_mm":rows, "issues":issues, "offline_probe_passed":not issues,
            "scope":"sampled_points_and_straight_chords_only", "machine_output_allowed":False,
            "machining_approved":False}


def require_fixture_probe(drawing, points_model_mm):
    """Fail-closed draft preflight for consumers of A403. Never authorizes output."""
    if drawing.fixture_setup_json is None:
        raise ValueError("尚未声明工件坐标和装夹。")
    d = normalized(json.loads(drawing.fixture_setup_json), drawing.process_catalog)
    report = probe(d, points_model_mm)
    if not report["offline_probe_passed"]:
        raise ValueError("点列未通过装夹检查：" + json.dumps(report["issues"][:8], ensure_ascii=False))
    return report


class FixtureCommands:
    def read_fixture_setup(self, document_id, expected_revision, points_model_mm=None):
        doc = self._write_guard(document_id, expected_revision)
        saved = doc.drawing.fixture_setup_json
        d = json.loads(saved) if saved else blank()
        try:
            return {"saved":saved is not None, "specification":d, **probe(d, points_model_mm)}
        except (ValueError, TypeError, OverflowError) as err:
            raise WorkbenchError("INVALID_FIXTURE", str(err)) from err

    def preview_fixture_setup(self, specification, document_id, expected_revision, points_model_mm=None):
        doc = self._write_guard(document_id, expected_revision)
        try:
            raw = encode(specification, doc.drawing.process_catalog)
            d = json.loads(raw)
            report = {"before":json.loads(doc.drawing.fixture_setup_json) if doc.drawing.fixture_setup_json else None,
                      "after":d, **probe(d, points_model_mm)}
        except (ValueError, TypeError, OverflowError) as err:
            raise WorkbenchError("INVALID_FIXTURE", str(err)) from err
        token = uuid4().hex
        self._fixture_ticket = (doc, doc.drawing, doc.revision, token, monotonic()+300, raw, report)
        return self._review_fixture(token)

    def _review_fixture(self, token):
        t = self._fixture_ticket
        if (not t or token != t[3] or self.document is not t[0] or self.document.drawing is not t[1]
                or self.document.revision != t[2] or monotonic() > t[4]):
            raise WorkbenchError("STALE_PREVIEW", "装夹候选已过期，请重新预览。")
        return {**deepcopy(t[6]), "fixture_preview_id":token, "desktop_confirmation_required":True}

    def _drop_fixture(self, token):
        if self._fixture_ticket and self._fixture_ticket[3] == token:
            self._fixture_ticket = None

    def _commit_fixture(self, token):
        self._review_fixture(token)
        doc, before, _, _, _, raw, _ = self._fixture_ticket
        if raw != before.fixture_setup_json:
            doc.edit(replace(before, fixture_setup_json=raw))
        self._drop_fixture(token)
        self._changed()
