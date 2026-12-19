"""Actual v15 R12 round-trip with distinct read-only S22 points and original action evidence."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from math import atan2, cos, degrees, hypot, nextafter, radians, sin
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, mixed_recipe_pair_probe as probe, planar_playback
from engraving.commands import Commands
import test_s18_r12_l_recipe_pair as registered
import test_s18_r12_mixed_island_pair as mixed
import test_s21_project_mixed_recipe_pair_plan as archive

_TOOL = "inspect_project_mixed_recipe_pair_plan_points"
_KEYS = ("operation_index", "operation_id", "model_hash", "entity_ids", "frame")


def at_fraction(step, fraction=.5):
    return [a + (b-a)*fraction for a,b in zip(step.start[:2], step.end[:2], strict=True)]


def arc_middle(step, opposite=False):
    arc = step.arc
    angle = radians(arc.start_angle + arc.sweep/2 + (180 if opposite else 0))
    return [arc.center[0] + arc.radius*cos(angle), arc.center[1] + arc.radius*sin(angle)]


def hits(step, point, diameter):
    if step.motion != "cut":
        return False
    radius = F(diameter)/2
    if step.arc is None:
        a,b,p = (tuple(map(F,row[:2])) for row in (step.start,step.end,point))
        d = tuple(y-x for x,y in zip(a,b,strict=True))
        q = tuple(y-x for x,y in zip(a,p,strict=True))
        t = max(F(0), min(F(1), sum(x*y for x,y in zip(q,d,strict=True))/sum(x*x for x in d)))
        return sum((y-t*x)**2 for x,y in zip(d,q,strict=True)) <= radius**2
    # Separate well-away-from-boundary reference: angle membership, not
    # polyline/chord, with actual finite arc endpoints also considered.
    arc = step.arc
    x,y = (p-c for p,c in zip(point,arc.center[:2],strict=True))
    angle = degrees(atan2(y,x)) % 360
    directed = ((angle-arc.start_angle) if arc.sweep > 0 else (arc.start_angle-angle)) % 360
    if directed <= abs(arc.sweep) and abs(hypot(x,y)-arc.radius) <= radius:
        return True
    return min(hypot(point[0]-end[0],point[1]-end[1]) for end in (step.start,step.end)) <= radius


def hit_any(operation, point):
    return any(hits(step, point, operation.tool.diameter_mm) for step in operation.steps)


def in_stock(box, p):
    l,b,r,t=box
    return l <= p[0] <= r and b <= p[1] <= t


class ProjectMixedPairPointTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = mixed.MixedIslandsPairTests.state
    prepare = archive.S21MixedRecipePairPlanTests.prepare
    identity = archive.S21MixedRecipePairPlanTests.identity
    refuse = archive.S21MixedRecipePairPlanTests.refuse

    def stored(self, *, far=False):
        declaration,rings,islands = mixed.fixture(self,far=far)
        confirm,_ = self.prepare(declaration)
        plan = self.tool(archive._CONFIRM,confirm)["plan"]
        filename=f"合成已核样点 {far}.cad.json"
        self.tool("save_project_as",{"path":filename,**self.c.guard()})
        self.tool("open_project",{"path":filename,**self.c.guard()})
        i=self.identity(plan)
        review=self.tool(archive._READ,i | {"limit":1})
        refs=i | {"review_hash":review["review_hash"]}
        return plan,rings,islands,refs,review

    def query(self, refs, report, points):
        return refs | {"lanes":[{key:row[key] for key in _KEYS} | {"points_work_xy_mm":samples}
                                for row,samples in zip(report["operations"],points,strict=True)]}

    def source_cuts(self, refs):
        current=self.c._project_mixed_recipe_pair_plan_snapshot(**{k:v for k,v in refs.items() if k!="review_hash"})
        return current[0][0]

    def check_samples(self, operation, requested, result):
        self.assertEqual(result["frame_count"],len(result["frames"]))
        self.assertEqual(result["point_count"],len(requested))
        observed=set()
        for frame in result["frames"]:
            limit=frame["completed_action_count"]
            for i,(xy,sample) in enumerate(zip(requested,frame["samples"],strict=True)):
                contact=[(k,move.start[2]) for k,move in enumerate(operation.steps[:limit])
                         if hits(move,xy,operation.tool.diameter_mm)]
                if contact:
                    final=min(contact,key=lambda row:(row[1],row[0]))
                    expected=(i,xy,"lowered",final[1],contact[0][0],final[0])
                    observed.update((contact[0][0],final[0]))
                else:
                    expected=(i,xy,"unreached",0.,None,None)
                self.assertEqual(tuple(sample[key] for key in ("index","xy_mm","status","z_mm",
                           "first_contact_action_index","last_lowering_action_index")),expected)
        self.assertEqual(result["cut_actions"],[{"index":i,**operation.steps[i].as_dict()} for i in sorted(observed)])

    def test_real_opposite_arcs_the_mixed_three_spans_and_same_numeric_xy_are_independent(self):
        for far in (False,True):
            with self.subTest(far=far):
                self.c=Commands()
                plan,(_,rect,l_island,notch),(l_id,rect_id),refs,review=self.stored(far=far)
                region=int(not far)
                trace=1-region
                paths=self.source_cuts(refs)
                stroke,clearing=paths[trace],paths[region]
                arcs={step.arc.sweep:step for step in stroke.steps if step.arc and step.path_ref[0]==0}
                self.assertEqual(set(arcs),{-180.,53.})
                positive,negative=arcs[53.],arcs[-180.]
                good_arcs=[arc_middle(positive),arc_middle(negative)]
                uncut_arcs=[arc_middle(negative,opposite=True),at_fraction(negative),arc_middle(positive,opposite=True)]
                self.assertTrue(all(hit_any(stroke,p) for p in good_arcs))
                self.assertFalse(any(hit_any(stroke,p) for p in uncut_arcs))
                witness=review["operations"][region]["mixed_island_pair_witnesses"]["layers"][0]
                three_points=[at_fraction(clearing.steps[i]) for i in witness["cut_action_indices"]]
                self.assertEqual([p[1] for p in three_points],[witness["work_y_mm"]]*3)

                ox,oy=clearing.frame.origin
                rectangle=[sum(p[0] for p in rect)/4-ox,sum(p[1] for p in rect)/4-oy]
                l_body=[sum(p[0] for p in l_island[:3])/3-ox,sum(p[1] for p in l_island[:3])/3-oy]
                entry=clearing.steps[witness["concavity_action_index"]]
                xmin,xmax=sorted((entry.start[0],entry.end[0]))
                n_left,n_right=min(p[0] for p in notch)-ox,max(p[0] for p in notch)-ox
                middle=[(max(xmin,n_left)+min(xmax,n_right))/2,entry.start[1]]
                self.assertTrue(n_left < middle[0] < n_right)
                self.assertTrue(min(p[1] for p in notch)-oy < middle[1] < max(p[1] for p in notch)-oy)
                self.assertFalse(any(hit_any(clearing,p) for p in (rectangle,l_body)))
                air=next(p for step in clearing.steps if step.motion=="connect"
                         for p in (at_fraction(step,t) for t in (.25,.5,.75)) if not hit_any(clearing,p))
                stock_trace=review["operations"][trace]["stock"]["bounds_work_mm"]
                shared_xy=None
                for step in clearing.steps:
                    if step.motion!="cut":
                        continue
                    lo,hi=sorted((step.start[0],step.end[0]))
                    x1,x2=max(lo,stock_trace[0]),min(hi,stock_trace[2])
                    point=[(x1+x2)/2,step.start[1]]
                    if x1 < x2 and in_stock(stock_trace,point) and not hit_any(stroke,point):
                        shared_xy=point
                        break
                self.assertIsNotNone(shared_xy)
                per_lane=[None,None]
                per_lane[trace]=[*good_arcs,*uncut_arcs,shared_xy]
                per_lane[region]=[*three_points,middle,rectangle,l_body,air,shared_xy]
                request=self.query(refs,review,per_lane)
                before=self.state()
                answer=self.tool(_TOOL,request)
                self.assertEqual(answer,self.c.inspect_project_mixed_recipe_pair_plan_points(**request))
                self.assertEqual(answer["scope"],probe.SCOPE)
                self.assertEqual(answer["source_review_hash"],refs["review_hash"])
                self.assertEqual(answer["probe_hash"],cam.canonical_digest({k:v for k,v in answer.items() if k!="probe_hash"}))
                for key in ("machine_ready","active_cam_operation","physical_verified","coverage_verified","writes_files",
                            "supports_export","inter_operation_motions_generated"):
                    self.assertFalse(answer[key])
                for i,entry in enumerate(answer["lanes"]):
                    self.assertEqual({key:entry[key] for key in _KEYS}, {key:review["operations"][i][key] for key in _KEYS})
                    self.check_samples(paths[i],per_lane[i],entry)
                self.assertNotEqual(answer["lanes"][region]["frame"],answer["lanes"][trace]["frame"])
                self.assertEqual(answer["lanes"][region]["frames"][-1]["samples"][-1]["status"],"lowered")
                self.assertEqual(answer["lanes"][trace]["frames"][-1]["samples"][-1]["status"],"unreached")
                self.assertEqual({row["entity_id"] for row in answer["lanes"][region]["islands"]},{l_id,rect_id})
                self.assertEqual({step["sweep_deg"] for step in answer["lanes"][trace]["cut_actions"] if step["type"]=="arc"},
                                 {-180.,53.})
                step=answer["lanes"][trace]["cut_actions"][0]
                from_s21=self.tool(archive._READ,refs | {"operation_index":trace,"offset":step["index"],"limit":1})
                self.assertEqual(from_s21["page"]["steps"],[step])
                self.assertEqual(self.state(),before)

    def test_closed_finite_line_footprint_respects_ulp_and_the_stock_edge(self):
        _,_,_,refs,review=self.stored()
        trace,region=self.source_cuts(refs)
        radius=F(region.tool.diameter_mm)/2
        row=min((step for step in region.steps if step.motion=="cut"),key=lambda step:step.start[1])
        x=at_fraction(row)[0]
        ordinate=F(row.start[1])-radius
        tangent=[x,float(ordinate)]
        self.assertEqual(F(tangent[1]),ordinate)
        missing=[x,nextafter(tangent[1],-float("inf"))]
        lower=review["operations"][1]["stock"]["bounds_work_mm"][:2]
        txy=at_fraction(next(step for step in trace.steps if step.motion=="cut"))
        request=self.query(refs,review,[[txy],[tangent,missing,lower]])
        answer=self.tool(_TOOL,request)
        self.check_samples(region,request["lanes"][1]["points_work_xy_mm"],answer["lanes"][1])
        self.assertEqual([s["status"] for s in answer["lanes"][1]["frames"][-1]["samples"]],
                         ["lowered","unreached","unreached"])
        bad=deepcopy(request)
        bad["lanes"][1]["points_work_xy_mm"][-1]=[nextafter(lower[0],-float("inf")),lower[1]]
        self.refuse(_TOOL,bad,"PLANAR_PROBE_OUTSIDE_STOCK")

    def test_wrong_lane_bindings_later_faults_and_budgets_do_not_emit_partial_samples(self):
        plan,_,_,refs,review=self.stored()
        paths=self.source_cuts(refs)
        points=[[at_fraction(next(step for step in path.steps if step.motion=="cut"))] for path in paths]
        request=self.query(refs,review,points)
        answer=self.tool(_TOOL,request)
        self.refuse(_TOOL,request | {"review_hash":"0"*64},"PREVIEW_MISMATCH")
        self.refuse(_TOOL,request | {"lanes":request["lanes"][::-1]},"INVALID_ARGUMENT")
        for field,value in (("operation_id",review["operations"][0]["operation_id"]),
                            ("model_hash",review["operations"][0]["model_hash"]),
                            ("entity_ids",request["lanes"][1]["entity_ids"][::-1]),
                            ("frame",request["lanes"][0]["frame"])):
            bad=deepcopy(request)
            bad["lanes"][1][field]=value
            self.refuse(_TOOL,bad,"PREVIEW_MISMATCH")
        huge=deepcopy(request)
        huge["lanes"][1]["points_work_xy_mm"]=[[2**53+1,0]]
        self.refuse(_TOOL,huge,"INVALID_ARGUMENT")
        duplicate=deepcopy(request)
        duplicate["lanes"][1]["points_work_xy_mm"]*=2
        self.refuse(_TOOL,duplicate,"INVALID_ARGUMENT")
        for extra in ({"output_path":"outside.eng"},{"source_path":"ordinary.cad.json"}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL,request | extra)

        actual=self.c._project_mixed_recipe_pair_plan_snapshot

        def bad_tail(*args,**kwargs):
            (parts,batch),report=actual(*args,**kwargs)
            last=parts[1]
            bad=replace(last.steps[-1],end=last.steps[-1].start)
            return ((parts[0],replace(last,steps=(*last.steps[:-1],bad))),batch),report

        with (patch.object(self.c,"_project_mixed_recipe_pair_plan_snapshot",side_effect=bad_tail),
              patch.object(planar_playback._PreparedProbe,"evaluate",side_effect=AssertionError("cannot sample early"))):
            self.refuse(_TOOL,request,"INVALID_TOOLPATH")

        # The previous exact S21 frozen report remains valid; even together
        # valid per-lane point sets cannot exceed the shared compute limit.
        each=max(entry["point_action_checks"] for entry in answer["lanes"])
        with (patch.object(probe.relief_playback,"MAX_POINT_TESTS",each),
              patch.object(planar_playback._PreparedProbe,"evaluate",side_effect=AssertionError("budget first"))):
            self.refuse(_TOOL,request,"RELIEF_PLAYBACK_LIMIT")
        with patch.object(probe,"MAX_REPORT_BYTES",20):
            self.refuse(_TOOL,request,"RELIEF_PLAYBACK_LIMIT")

        rect=plan["islands"][0]["entity_id"]
        self.c.move_entities([rect],(.125,0.),**self.c.guard())
        self.refuse(_TOOL,request,"STALE_DOCUMENT")
        self.refuse(_TOOL,request | self.c.guard(),"STALE_PROJECT_RECIPE_PLAN_SOURCE")


if __name__ == "__main__":
    unittest.main()
