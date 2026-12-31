"""Synthetic design-space oracles only. No external files, CAM or machine tests."""
import asyncio
from dataclasses import replace
import json
from math import hypot, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QPushButton
from engraving.basic_surface import evaluate,read_surfaces
from engraving.basic_surface_commands import summary
from engraving.commands import Commands,PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document,Drawing,WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.spatial_design import Origin,SpatialObject
from engraving.surface_repair import SurfaceRepair

P=((0,0,2),(6,0,2),(6,4,2),(0,4,2))
Q=((6,0,2),(0,0,2),(0,0,7),(6,0,7))
G=((6,-3,3),(0,-3,3),(0,-7,3),(6,-7,3))
def make(mode,rows,**kw):
    return SurfaceRepair("out",mode,tuple("p"+str(i) for i in range(len(rows))),rows,**kw)
def shifted(row,delta):
    return tuple(tuple(a+b for a,b in zip(v,delta)) for v in row)

class Geometry(unittest.TestCase):
    def test_combine_is_a_collection_not_welding(self):
        r=make("combine_faces",(P,Q))
        self.assertEqual(r.geometry.vertices,P+Q)
        self.assertEqual(r.geometry.faces,((0,1,2),(0,2,3),(4,5,6),(4,6,7)))
        self.assertEqual(summary(r)["components"],["p0","p1"])
        with self.assertRaises(ValueError): evaluate(r,.5,.5)
        with self.assertRaises(ValueError): make("combine_faces",(P,))

    def test_extend_only_selected_edge_retains_winding_after_cyclic_selection(self):
        r=make("extend_edge",(P,),edges=[1],distance_mm=2.5)
        self.assertEqual(r.geometry.vertices,((0,0,2),(8.5,0,2),(8.5,4,2),(0,4,2)))
        self.assertEqual(evaluate(r,.5,1),(4.25,4,2))
        r=make("extend_edge",(Q,),edges=[0],distance_mm=2)
        self.assertEqual(r.geometry.vertices[:2],((6,0,0),(0,0,0)))
        for kw in (dict(edges=[True],distance_mm=2),dict(edges=[0],distance_mm=-1)):
            with self.assertRaises(ValueError): make("extend_edge",(P,),**kw)
        with self.assertRaises(ValueError):
            make("extend_edge",(((0,0,0),(1,0,0),(2,2,0),(1,2,0)),),edges=[0],distance_mm=1)

    def test_fair_surface_bounded_displacement_and_unchanged_center(self):
        z=((0,0,2),(6,0,2),(6,4,6),(0,4,2))
        r=make("fair_patch",(z,),distance_mm=.5)
        self.assertEqual(tuple(p[2] for p in r.geometry.vertices),(1.5,2.5,5.5,2.5))
        self.assertEqual(evaluate(r,.5,.5),(3,2,3))
        for a,b in zip(z,r.geometry.vertices):
            self.assertLessEqual(hypot(*(x-y for x,y in zip(a,b))),.5)
        with self.assertRaises(ValueError): make("fair_patch",(P,),distance_mm=2)

    def test_clip_positive_side_triangle_pentagon_and_winding(self):
        kw=dict(origin_mm=(1,0,0),vector=(1,1,0))
        r=make("clip_plane",(P,),**kw)
        self.assertEqual(r.geometry.vertices,((1,0,2),(6,0,2),(6,4,2),(0,4,2),(0,1,2)))
        r=make("clip_plane",(P,),**(kw|{"vector":(-1,-1,0)}))
        self.assertEqual(r.geometry.vertices,((0,0,2),(1,0,2),(0,1,2)))
        for vec in ((0,0,0),(0,0,1)):
            with self.assertRaises(ValueError): make("clip_plane",(P,),origin_mm=P[0],vector=vec)
        with self.assertRaises(ValueError): make("clip_plane",(P,),origin_mm=(1,0,0),vector=(1,3,0))

    def test_round_is_a_quarter_circle_not_a_chamfer_and_not_auto_trimmed(self):
        r=make("round_corner",(P,Q),edges=[0,0],distance_mm=2,segments=4)
        self.assertEqual(evaluate(r,.5,0),(3,2,2))
        self.assertEqual(evaluate(r,.5,1),(3,0,4))
        _,y,z=evaluate(r,.5,.5)
        self.assertAlmostEqual(y,2-sqrt(2));self.assertAlmostEqual(z,4-sqrt(2))
        self.assertAlmostEqual(hypot(y-2,z-4),2)
        self.assertEqual(r.source_xyz_mm,(P,Q))
        self.assertFalse(summary(r)["source_faces_trimmed"])
        self.assertEqual(r.geometry.faces[:2],((0,2,3),(0,3,1)))
        for face,rad in [(shifted(Q,(0,.5,0)),2),(Q,4),(G,2),(Q[::-1],2)]:
            with self.assertRaises(ValueError): make("round_corner",(P,face),edges=[0,0],distance_mm=rad,segments=4)

    def test_stitch_explicit_rims_g1_and_monotonicity(self):
        r=make("stitch_edges",(P,G),edges=[0,0],segments=8)
        self.assertEqual(evaluate(r,.25,0),(1.5,0,2))
        self.assertEqual(evaluate(r,.25,1),(1.5,-3,3))
        self.assertEqual(evaluate(r,.25,.5),(1.5,-1.5,2.5))
        y=[evaluate(r,.25,j/16)[1] for j in range(17)]
        self.assertTrue(all(a>b for a,b in zip(y,y[1:])))
        # Tangent at either end lies in its own input plane.
        for v,near in ((0,1e-6),(1,1-1e-6)):
            a=evaluate(r,0,v);b=evaluate(r,0,near)
            self.assertLess(abs((b[2]-a[2])/(b[1]-a[1])),1e-5)
        for bad in (Q,G[::-1],shifted(G,(0,7,0)),shifted(G,(1,0,0))):
            with self.assertRaises(ValueError): make("stitch_edges",(P,bad),edges=[0,0],segments=3)

class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.source=SpatialObject("pad","bilinear_patch",Origin("authored"),P)
        self.old=Drawing(spatial_objects=(self.source,))
        self.c=Commands(); self.c.document=Document(self.old)
        self.kw={"mode":"extend_edge","source_ids":["pad"],"edges":[2],"distance_mm":1.5}

    def test_shared_preview_undo_native_reopen_and_corruption(self):
        c=self.c
        report=c.preview_basic_surface(**self.kw,**c.guard())
        self.assertIs(c.document.drawing,self.old)
        c._commit_surface(report["surface_preview_id"])
        d=c.document.drawing; r=d.surface_recipes[0]
        self.assertEqual(d.spatial_objects[0],self.source)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,self.old)
        c.redo(**c.guard());self.assertEqual(c.document.drawing,d)
        with self.assertRaises(WorkbenchError):
            c.document.edit(replace(d,surface_recipes=(replace(r,edges=[1]),)))
        self.assertEqual(c.document.drawing,d)
        c.document.edit(replace(d,spatial_objects=(r.geometry,)))
        path=self.root/"design.cad.json"
        c.save_project_as(path,**c.guard());c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing.surface_recipes,(r,))
        self.assertEqual(c.inspect_basic_surface(r.result_id,c.document.id)["direct_dependencies"],{"pad":"missing"})
        raw=json.loads(path.read_text("utf-8"));self.assertEqual(raw["schema_version"],39)
        for version,edge in ((38,2),(37,2),(39,1)):
            corrupt=json.loads(json.dumps(raw));corrupt["schema_version"]=version
            corrupt["basic_surface_history"][0]["edges"]=[edge]
            path.write_text(json.dumps(corrupt),encoding="utf-8")
            with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())

    def test_invalid_edit_revokes_only_current_preview_and_ui_rechecks(self):
        c=self.c; key=c.preview_basic_surface(**self.kw,**c.guard())["surface_preview_id"]
        with self.assertRaises(WorkbenchError):
            c.preview_basic_surface(**(self.kw|{"edges":[2,2]}),**c.guard())
        with self.assertRaises(WorkbenchError): c._commit_surface(key)
        self.assertIs(c.document.drawing,self.old)
        row=make("round_corner",(P,Q),edges=[0,0],distance_mm=1,segments=4).wire()
        with self.assertRaises(ValueError):
            read_surfaces([row|{"segments":1000000}],advanced=True,repairs=True)

    def test_desktop_and_remote_share_one_candidate_no_remote_commit(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands;c.document=Document(self.old)
        def action(label): next(a for a in w.actions() if a.text()==label).trigger()
        def buttons(d): return {b.text():b for b in d.findChildren(QPushButton)}
        action("构造基础曲面…");d=w._operation_form
        mode=next(cb for cb in d.findChildren(QComboBox) if cb.findData("extend_edge")>=0)
        mode.setCurrentIndex(mode.findData("extend_edge"));buttons(d)["加入末尾"].click()
        d.findChild(QLineEdit,"a308_edges").setText("2")
        edit=d.findChild(QLineEdit,"a308_distance_mm");edit.setText("1.5")
        buttons(d)["预览"].click();self.assertTrue(buttons(d)["确定"].isEnabled())
        edit.setText("2");self.assertFalse(buttons(d)["确定"].isEnabled());buttons(d)["取消"].click()
        async def preview():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":c.call_local(n,data,ws)}):
                response=await make_server(self.root).call_tool("preview_basic_surface",self.kw|c.guard())
                return response.structured_content["result"]
        r=asyncio.run(preview());self.assertIs(c.document.drawing,self.old)
        self.assertNotIn("_commit_surface",PUBLIC_TOOLS)
        action("复核基础曲面候选…");d=w._operation_form;buttons(d)["预览"].click();buttons(d)["确定"].click()
        self.assertEqual(c.document.drawing.spatial_objects[-1].id,r["recipe"]["result_id"])
