"""A413. Offline editing intentions; motion is always re-derived, never persisted."""
from copy import deepcopy
from dataclasses import replace
import json
from math import cos, isfinite, radians, sin
import re
from time import monotonic
from uuid import uuid4

from . import cam, toolpath_model
from .document import CamOperation, WorkbenchError
from .process_sequence import _path_actions

MAX_ROWS = 4096
LIMITS = {"pieces", "sort", "depth_mm", "max_stepdown_mm"}
BASE_POLICY = {"pieces": 1, "sort": "source"}  # display only; never supply a missing machining parameter


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def identifier(s):
    return type(s) is str and 0 < len(s) <= 96 and s.strip() == s and s.isprintable()


def digest(s):
    return type(s) is str and re.fullmatch("[0-9a-f]{64}", s) is not None


def check_fields(d):
    require(type(d) is dict and set(d) <= LIMITS, "模板含未知字段；不能带入几何、刀位或参考轨迹。")
    for k, v in d.items():
        if k == "pieces":
            require(type(v) is int and 1 <= v <= 32, "每个切段可等分为 1–32 段。")
        elif k == "sort":
            require(v in ("source", "reverse_paths"), "指定层内原顺序或倒排路径，不反向走段。")
        else:
            require(type(v) in (float,int) and 0 < v <= 1000000 and isfinite(v), "模板深度/层深必须明确为正毫米。")


def check_order(order):
    require(type(order) is list and len(order) <= MAX_ROWS and
            all(type(i) is int and 0 <= i < MAX_ROWS for i in order) and
            len(set(order)) == len(order), "手工顺序须使用互不重复的零基路径号。")


def native(data):
    """Canonical, bounded and geometry-free v45 envelope. Preserve orphaned edits for explicit removal."""
    require(type(data) is dict and data.keys() == {"templates", "edits"}, "编辑记录结构无效。")
    ts, es = data["templates"], data["edits"]
    require(type(ts) is list and len(ts)<=128 and type(es) is list and len(es)<=128, "编辑记录过多。")
    seen = set()
    for t in ts:
        require(type(t) is dict and t.keys()=={"name","parent","fields"} and identifier(t["name"])
                and t["name"] not in seen and (t["parent"] is None or
                identifier(t["parent"]) and t["parent"] in seen), "模板名重复、父模板缺失或继承成环。")
        check_fields(t["fields"])
        seen.add(t["name"])
    keys = set()
    for e in es:
        require(type(e) is dict and e.keys()=={"operation","rest_tool","base","template","fields","order"}
                and identifier(e["operation"]) and (e["rest_tool"] is None or identifier(e["rest_tool"]))
                and digest(e["base"]) and (e["template"] is None or identifier(e["template"]) and
                                          e["template"] in seen), "人工编辑引用或来源摘要无效。")
        check_fields(e["fields"]); check_order(e["order"])
        key=(e["operation"],e["rest_tool"])
        require(key not in keys, "同一来源存在两份未协调的人工编辑。"); keys.add(key)
    raw=json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",",":"), allow_nan=False)
    require(len(raw)<=262144, "编辑意图超出存储预算。")
    return raw


def records(drawing):
    return json.loads(drawing.path_edits_json) if drawing.path_edits_json else {"templates":[],"edits":[]}


def inherited(templates, name, overrides):
    result=BASE_POLICY.copy()
    if name is not None:
        by_name={t["name"]:t for t in templates}
        chain=[]
        while name is not None:
            require(identifier(name) and name in by_name and len(chain)<128, "模板不存在或继承无效。")
            t=by_name[name]; chain.append(t["fields"]); name=t["parent"]
        for fields in reversed(chain):
            result.update(fields)
    check_fields(overrides); result.update(overrides)
    return result


def split_row(row,n):
    a=row["start_mm"]; b=row["end_mm"]; arc=row["type"]=="arc"
    pts=[a]
    for j in range(1,n):
        f=j/n
        if arc:
            theta=radians((row["start_angle_deg"]+row["sweep_deg"]*f)%360)
            x,y,z=row["center_mm"]; r=row["radius_mm"]
            p=[x+r*cos(theta),y+r*sin(theta),z]
        else:
            p=[lo+(hi-lo)*f for lo,hi in zip(a,b,strict=True)]
        pts.append(p)
    pts.append(b)
    for j in range(n):
        start,end=pts[j:j+2]
        require(start != end or arc and n==1 and abs(row["sweep_deg"])==360,
                "等分后的端点不可区分，未生成零长度近似。")
        out=dict(row,start_mm=start,end_mm=end,part=j,parts=n)
        if arc:
            out.update(start_angle_deg=(row["start_angle_deg"]+row["sweep_deg"]*j/n)%360,
                       sweep_deg=row["sweep_deg"]/n)
            toolpath_model._read_arc(out,tuple(start),tuple(end),"A413 分段圆弧")
        yield out


def calculate(c,doc,operation,rest,policy,order):
    drawing=doc.drawing; rev=doc.revision
    require(identifier(operation) and (rest is None or identifier(rest)), "工序或补角刀具版本无效。")
    op=next((x for x in drawing.cam_operations if x.id==operation),None)
    require(type(op) is CamOperation and op.enabled, "请选择已启用的二维工序；既有刀路不是设计来源。")
    info,_=c._cam_entry(doc,op)
    require(not info["stale"] and info["dependency_status"]=="current",
            "源工序已过期或依据未知；人工标记仍在，请先在工艺树复核重算。")
    spec=info["parameters"]
    require(spec["mode"] in ("declared_region","declared_contour"), "仅支持二维轮廓、区域或可证矩形补角。")
    guard=dict(document_id=doc.id,expected_revision=rev)
    layers={}; count=0
    def add(level,path,row):
        nonlocal count
        count+=policy["pieces"]
        require(count<=MAX_ROWS, "离线编辑分段数超限；未截断生成。")
        rows=layers.setdefault(level,{}).setdefault(path,[])
        idx=len(rows)//policy["pieces"]
        for part in split_row(dict(row,original_cut_index=idx),policy["pieces"]):
            rows.append(part)
    if rest is None:
        params=dict(spec)
        for k in ("depth_mm","max_stepdown_mm"):
            if k in policy:
                params[k]=policy[k]
        fresh=c.cam_preview(list(op.entity_ids),params,**guard)
        for row in _path_actions(fresh,op,toolpath_model.MAX_STEPS):
            if row["motion"]=="cut":
                add(*row["path_ref"],row)
    else:
        require(not ({"depth_mm","max_stepdown_mm"} & policy.keys()),
                "补角继承前序余料证明的层深，不允许模板重设。")
        source=c.read_corner_rest(operation,rest,**guard)
        require(bool(source["items"]), "前序没有可证的补角切段。")
        for li,z in enumerate(source["levels_work_z_mm"]):
            for corner in source["items"]:
                pi=corner["vertex_index"]
                pts=corner["candidate_centers_work_xy_mm"]
                for a,b in zip(pts,pts[1:]):
                    add(li,pi,dict(type="line",motion="cut",path_ref=[li,pi],tool_id=rest,
                        start_mm=[*a,z],end_mm=[*b,z],entity_id=spec["boundary_id"],path_closed=False,
                        operation_id=operation))
    require(bool(layers), "没有可编辑的切削几何。")
    result=[]; layouts=[]
    for level,paths in layers.items():
        ids=list(paths)
        seq=order or (ids[::-1] if policy["sort"]=="reverse_paths" else ids)
        require(len(seq)==len(ids) and set(seq)==set(ids), "手工顺序必须对每个深度层恰好列全现有路径。")
        layouts.append(dict(level=level,source_paths=ids,edited_order=list(seq)))
        for pid in seq:
            result.extend(paths[pid])
    require(c._write_guard(doc.id,rev) is doc and doc.drawing is drawing,"计算中工程发生变化。")
    # Native identities are independent of session revision. Do not use a paged preview/session digest.
    baseline=cam.canonical_digest({"algorithm":"a413-1","operation":op.id,"source":op.source_hash,
                "dependency":op.dependency_hash,"rest_tool":rest,
                "rest_diameter_mm":source["finish_diameter_mm"] if rest else None})
    return baseline,layouts,result


class PathEditCommands:
    def path_edit_catalog(self,document_id,expected_revision):
        doc=self._write_guard(document_id,expected_revision)
        out=records(doc.drawing)
        for row in out["edits"]:
            row["edit_hash"]=cam.canonical_digest(row)
        return out

    def read_path_edit(self,operation,document_id,expected_revision,*,rest_tool=None,offset=0,limit=40):
        doc=self._write_guard(document_id,expected_revision)
        try:
            require(type(offset) is int and offset>=0 and type(limit) is int and 1<=limit<=100,"页范围无效。")
            r=records(doc.drawing); key=(operation,rest_tool)
            e=next((x for x in r["edits"] if (x["operation"],x["rest_tool"])==key),None)
            policy=inherited(r["templates"],e["template"] if e else None,e["fields"] if e else {})
            # Check provenance before applying any prior order to a changed layout.
            base,layouts,rows=calculate(self,doc,operation,rest_tool,BASE_POLICY,[])
            conflict=bool(e and base!=e["base"])
            if e and not conflict:
                base,layouts,rows=calculate(self,doc,operation,rest_tool,policy,e["order"])
            require(offset<=len(rows),"页偏移越界。")
            return dict(operation=operation,rest_tool=rest_tool,current_base=base,saved_edit=e,
                        edit_hash=cam.canonical_digest(e) if e else None,conflict=conflict,
                        scope="fresh_unedited" if not e or conflict else "offline_manual_view",
                        layers=layouts,count=len(rows),rows=rows[offset:offset+limit],
                        next_offset=offset+limit if offset+limit<len(rows) else None,
                        includes_link_moves=False,machine_output_allowed=False,machining_approved=False)
        except (ValueError,TypeError,OverflowError) as exc:
            raise WorkbenchError("PATH_EDIT_REJECTED",str(exc)) from exc

    def preview_path_edit(self,specification,document_id,expected_revision):
        doc=self._write_guard(document_id,expected_revision); drawing=doc.drawing
        r=records(drawing); s=deepcopy(specification)
        try:
            require(type(s) is dict,"编辑提议必须是对象。")
            action=s.get("action"); delta={}
            if action=="template":
                require(s.keys()=={"action","name","parent","fields"},"模板需名称、父模板和显式覆盖。")
                r["templates"].append({k:s[k] for k in ("name","parent","fields")})
                raw=native(r)
                delta["resolved_fields"]=inherited(r["templates"],s["name"],{})
            else:
                common={"action","operation","rest_tool","previous_edit"}
                require(action in ("apply","rebind","discard") and s.keys()==(common if action=="discard"
                        else common|{"template","fields","order","current_base"}),"动作或字段不受支持。")
                key=(s["operation"],s["rest_tool"])
                old=next((e for e in r["edits"] if (e["operation"],e["rest_tool"])==key),None)
                require(s["previous_edit"]==(cam.canonical_digest(old) if old else None),
                        "人工编辑已变化，请先重新读取并复核。")
                if old: r["edits"].remove(old)
                if action=="discard":
                    require(old is not None,"没有可丢弃的编辑。")
                    delta["discarded"]=old
                else:
                    pol=inherited(r["templates"],s["template"],s["fields"]);check_order(s["order"])
                    baseline,_,_=calculate(self,doc,*key,BASE_POLICY,[])
                    require(s["current_base"]==baseline,"须先读取当前设计/工序来源。")
                    conflict=bool(old and baseline!=old["base"])
                    require((action=="rebind")==conflict, "冲突不能静默覆盖；仅过期编辑可选明确重绑。")
                    _,layouts,rows=calculate(self,doc,*key,pol,s["order"])
                    edit=dict(operation=key[0],rest_tool=key[1],base=baseline,template=s["template"],
                              fields=s["fields"],order=s["order"])
                    r["edits"].append(edit)
                    delta.update(previous=old,current=edit,conflict_resolved=conflict,resolved_fields=pol,
                                 layers=layouts,cut_parts=len(rows),first_parts=rows[:8],last_part=rows[-1])
                raw=native(r) if r["edits"] or r["templates"] else None
            require(self._write_guard(document_id,expected_revision) is doc and doc.drawing is drawing,
                    "提议期间工程发生变化。")
        except (ValueError,TypeError,OverflowError) as exc:
            raise WorkbenchError("PATH_EDIT_REJECTED",str(exc)) from exc
        token=uuid4().hex
        report=dict(action=action,request=s,**delta,machine_output_allowed=False,includes_link_moves=False,
                    desktop_confirmation_required=True,path_edit_preview_id=token)
        self._path_edit_ticket=(doc,drawing,doc.revision,token,monotonic()+300,raw,report)
        return deepcopy(report)

    def _review_path_edit(self,token):
        t=self._path_edit_ticket
        if (not t or token!=t[3] or t[0] is not self.document or t[1] is not t[0].drawing or
                t[2]!=t[0].revision or monotonic()>=t[4]):
            raise WorkbenchError("STALE_PREVIEW","路径编辑预览已过期。")
        return deepcopy(t[6])

    def _drop_path_edit(self,token):
        if self._path_edit_ticket and self._path_edit_ticket[3]==token:
            self._path_edit_ticket=None

    def _commit_path_edit(self,token):
        self._review_path_edit(token);doc,drawing,_,_,_,raw,_=self._path_edit_ticket
        if raw!=drawing.path_edits_json:
            doc.edit(replace(drawing,path_edits_json=raw));self._changed()
        self._drop_path_edit(token)
        return {"revision":doc.revision}
