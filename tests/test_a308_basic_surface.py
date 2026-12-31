"""Public synthetic geometry; do not substitute original projects or controller output."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication,QEvent
from PySide6.QtWidgets import QApplication,QComboBox,QLabel,QLineEdit,QPushButton
from engraving.basic_surface import SurfaceRecipe,evaluate
from engraving.basic_surface_panel import open_surface_history
from engraving.commands import Commands,PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document,Drawing,WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.spatial_design import SpatialObject,Origin

PROFILE=((2,0,1),(2,0,5))
def recipe(mode,lines,**kw):
    return SurfaceRecipe("out",mode,tuple("s"+str(i) for i in range(len(lines))),lines,**kw)
def spin(line=PROFILE,**change):
    return recipe("revolve",(line,),**(dict(origin_mm=(0,0,0),vector=(0,0,3),
                  start_deg=0,end_deg=360,segments=4)|change))
def loop(points):
    return tuple(zip(points,points[1:]+points[:1]))

class Geometry(unittest.TestCase):
    def test_concave_oblique_boundary_and_winding(self):
        flat=((0,0),(5,0),(5,1),(2,1),(2,4),(0,4))
        for pts,sign in ((flat,1),(flat[::-1],-1)):
            coords=tuple((x,y,2*x-3*y+7) for x,y in pts)
            obj=recipe("boundary",loop(coords)).geometry
            self.assertEqual(obj.vertices,coords)
            def twice(face):
                (a,b,_),(c,d,_),(e,f,_)=[obj.vertices[i] for i in face]
                return (c-a)*(f-b)-(d-b)*(e-a)
            areas=list(map(twice,obj.faces))
            self.assertEqual(len(areas),4)
            self.assertTrue(all(x*sign>0 for x in areas))
            self.assertEqual(sum(areas),22*sign)

    def test_unclosed_crossing_nonplanar_and_coincident_boundaries_fail(self):
        for points in (((0,0,0),(2,2,0),(0,2,0),(2,0,0)),
                       ((0,0,0),(1,0,0),(1,1,0),(0,1,1)),
                       ((0,0,0),(1,0,0),(2,0,0),(2,1,0)),
                       ((0,0,0),(2,0,0),(2,2,0),(1,0,0),(0,2,0))):
            with self.subTest(points=points),self.assertRaises(ValueError): recipe("boundary",loop(points))
        good=loop(((0,0,0),(2,0,0),(0,2,0)))
        with self.assertRaises(ValueError): recipe("boundary",(good[0][::-1],*good[1:]))

    def test_ruled_preserves_order_and_skew_not_two_flat_facets(self):
        r=recipe("ruled",(((0,0,0),(4,0,0)),((0,2,0),(4,2,8))))
        self.assertEqual(r.geometry.kind,"bilinear_patch")
        self.assertEqual(evaluate(r,.5,.5),(2,1,2))
        self.assertEqual(evaluate(r,1,1),(4,2,8))
        with self.assertRaises(ValueError): recipe("ruled",(((0,0,0),(4,0,0)),((4,2,0),(0,2,0))))

    def test_extrusion_sign_direction_and_oblique_terminal_plane(self):
        src=((0,0,0),(2,0,0))
        a=recipe("extrude",(src,),vector=(0,3,4),distance_mm=-10)
        self.assertEqual(a.geometry.vertices,(src[0],src[1],(2,-6,-8),(0,-6,-8)))
        n=((2,4,9),(1,4,10))  # plane z=x+2; direction independent of normal
        b=recipe("extrude_to_plane",(src,n),origin_mm=(0,0,2),vector=(0,0,3))
        self.assertEqual(b.geometry.vertices,(src[0],src[1],(2,0,4),(0,0,2)))
        for kw in (dict(vector=(0,0,-1)),dict(vector=(1,0,1))):
            with self.assertRaises(ValueError): recipe("extrude_to_plane",(src,n),origin_mm=(0,0,2),**kw)
        for kw in (dict(distance_mm=0,vector=(0,1,0)),dict(distance_mm=2,vector=(1,0,0)),
                   dict(distance_mm=2,vector=(0,1,0),end_deg=4)):
            with self.assertRaises(ValueError): recipe("extrude",(src,),**kw)

    def test_revolution_periodic_seam_partial_sector_poles_and_analytic_points(self):
        r=spin()
        self.assertEqual((len(r.geometry.vertices),len(r.geometry.faces)),(8,8))
        self.assertEqual(r.geometry.vertices[2],(0,2,1))
        self.assertIn((6,0,7),r.geometry.faces)
        for component,expected in zip(evaluate(r,.5,.125),(2**.5,2**.5,3)):
            self.assertAlmostEqual(component,expected)
        self.assertEqual(evaluate(r,1,1),PROFILE[1])
        self.assertEqual(evaluate(spin(vector=(0,0,-3)),0,.25),(0,-2,1))
        part=spin(start_deg=-90,end_deg=90,segments=2)
        self.assertEqual(part.geometry.vertices[-2],(0,2,1))
        self.assertEqual((len(part.geometry.vertices),len(part.geometry.faces)),(6,4))
        cone=spin(((0,0,7),(2,0,1)))
        self.assertEqual((len(cone.geometry.vertices),len(cone.geometry.faces)),(5,4))
        self.assertEqual(cone.geometry.vertices.count((0,0,7)),1)
        # Non-coordinate axis with displaced origin, independently known 180-degree image.
        oblique=spin(((1,1,3),(3,3,3)),origin_mm=(1,1,1),vector=(1,1,0))
        self.assertEqual(evaluate(oblique,1,.5),(3,3,-1))

    def test_no_auto_axis_span_segments_or_crossing_acceptance(self):
        for line,kw in ((PROFILE,{"vector":(0,0,0)}),(PROFILE,{"start_deg":90,"end_deg":0}),
                        (PROFILE,{"start_deg":-300,"end_deg":300}),(PROFILE,{"segments":2}),
                        (PROFILE,{"segments":True}),(PROFILE,{"segments":257}),
                        (((0,0,1),(0,0,3)),{}),(((-1,0,1),(1,0,2)),{}),
                        (((2,0,1),(0,1,2)),{})):
            with self.subTest(line=line,kw=kw),self.assertRaises(ValueError): spin(line,**kw)

class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.source=SpatialObject("profile","line",Origin("authored"),PROFILE)
        self.old=Drawing(spatial_objects=(self.source,))
        self.c=Commands()
        self.c.document=Document(self.old)
        self.args=dict(mode="revolve",source_ids=["profile"],origin_mm=[0,0,0],vector=[0,0,2],
                       start_deg=0,end_deg=360,segments=4)
    def propose(self):
        return self.c.call_local("preview_basic_surface",self.args|self.c.guard(),self.root)
    def test_ticket_is_bound_undo_metadata_edit_save_reopen_and_source_detach(self):
        c=self.c
        a,b=self.propose(),self.propose()
        self.assertIs(c.document.drawing,self.old)
        c._drop_surface(a["surface_preview_id"])
        with self.assertRaises(WorkbenchError): c._commit_surface(a["surface_preview_id"])
        self.assertNotIn("_commit_surface",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):
            c.call_local("_commit_surface",dict(key=b["surface_preview_id"]),self.root)
        c._commit_surface(b["surface_preview_id"])
        drawing=c.document.drawing
        r=drawing.surface_recipes[0]
        for records in ((r,r),[r],(replace(r,result_id="absent"),)):
            with self.subTest(records=records),self.assertRaises(WorkbenchError):
                c.document.edit(replace(drawing,surface_recipes=records))
            self.assertIs(c.document.drawing,drawing)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,self.old)
        c.redo(**c.guard());self.assertEqual(c.document.drawing,drawing)
        d=replace(drawing,spatial_objects=(drawing.spatial_objects[-1],))
        c.document.edit(d)
        p=self.root/"shape.cad.json";c.save_project_as(p,**c.guard())
        raw=json.loads(p.read_text("utf-8"))
        self.assertEqual((raw["schema_version"],raw["basic_surface_base_schema_version"]),(37,32))
        c.open_project(p,**c.guard())
        state=c.inspect_basic_surface(r.result_id,c.document.id,u=.5,v=.25)
        self.assertEqual(state["design_xyz_mm"],(0,2,3))
        self.assertEqual(state["direct_dependencies"],{"profile":"missing"})
        self.assertFalse(c.document.drawing.cam_operations)
        raw["spatial_objects"][-1]["xyz_mm"][0][0]+=1
        p.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(p,**c.guard())

    def test_new_document_and_invalidated_preview(self):
        key=self.propose()["surface_preview_id"]
        self.c.document=Document(self.old)
        with self.assertRaises(WorkbenchError): self.c._commit_surface(key)
        key=self.propose()["surface_preview_id"]
        with self.assertRaises(WorkbenchError):
            self.c.preview_basic_surface(**(self.args|{"source_ids":["not-present"]}),**self.c.guard())
        with self.assertRaises(WorkbenchError): self.c._commit_surface(key)

    def test_manual_and_external_candidates_share_desktop_confirmation_and_history_lifetime(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        c=w.commands
        c.document=Document(self.old)
        def action(label): next(a for a in w.actions() if a.text()==label).trigger()
        def buttons(d): return {b.text():b for b in d.findChildren(QPushButton)}
        action("构造基础曲面…")
        d=w._operation_form
        m=next(cb for cb in d.findChildren(QComboBox) if cb.findData("extrude")>=0)
        m.setCurrentIndex(m.findData("extrude"))
        buttons(d)["加入末尾"].click()
        d.findChild(QLineEdit,"a308_vector").setText("0,1,0")
        ed=d.findChild(QLineEdit,"a308_distance_mm")
        ed.setText("5");buttons(d)["预览"].click()
        self.assertTrue(buttons(d)["确定"].isEnabled())
        ed.setText("6");self.assertFalse(buttons(d)["确定"].isEnabled())
        buttons(d)["取消"].click();self.assertIs(c.document.drawing,self.old)
        async def external():
            server=make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":c.call_local(n,data,ws)}):
                return (await server.call_tool("preview_basic_surface",self.args|c.guard())).structured_content["result"]
        r=asyncio.run(external())
        action("复核基础曲面候选…");d=w._operation_form
        buttons(d)["预览"].click()
        self.assertTrue(any("近似网格" in label.text() for label in d.findChildren(QLabel)))
        buttons(d)["确定"].click()
        self.assertEqual(c.document.drawing.spatial_objects[-1].id,r["recipe"]["result_id"])
        with patch.object(c,"inspect_basic_surface",wraps=c.inspect_basic_surface) as inspect:
            x,y=open_surface_history(w),open_surface_history(w)
            self.assertEqual(inspect.call_count,2)
            x.reject();w._document_refreshed.emit();self.assertEqual(inspect.call_count,3)
            y.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            w._document_refreshed.emit();self.assertEqual(inspect.call_count,3)
