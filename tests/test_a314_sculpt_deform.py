"""A314 independent synthetic expectations. No private geometry or machine validation."""
import asyncio
from dataclasses import replace
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QComboBox,QPushButton
from engraving.commands import Commands,PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Entity,WorkbenchError
from engraving.geometry import Line,Polyline,Vertex
from engraving.height_grid import DESIGN_Z,SOURCE_Z,HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.sculpt_brush_panel import StrokePad,screen
from engraving.sculpt_deform import deform
from engraving.sculpt_deform_panel import open_deform
from engraving.sculpt_layer_panel import open_sculpt
from engraving.sculpt_layers import F,Policy,initialize
from engraving.spatial_design import Origin,SpatialObject


def seed(c=None,*,flow=None,policy=Policy(),pitch=(1.,1.),basis=DESIGN_Z):
    c=c or Commands()
    src=HeightGrid("input","synthetic",7,7,(-3.,-3.),pitch,bytes(49*4),
                   z_basis=basis,z_datum_mm=0. if basis==DESIGN_Z else None)
    r,g=initialize(src,"model");buf=bytearray(r.flow)
    for (x,y),v in (flow or {}).items():F.pack_into(buf,4*((y+3)*7+x+3),v)
    r=replace(r,flow=bytes(buf),policy=policy);g=replace(g,elevations=r.composite())
    guide=Entity("rail",Line((-2.,-1.),(2.,-1.)))
    curved=Entity("arc",Polyline((Vertex(-1,0,.5),Vertex(1,0))))
    profile=SpatialObject("profile","line",Origin("authored"),((-1,-1,2),(1,-1,4)))
    c.document.edit(replace(c.document.drawing,entities=(guide,curved),height_grids=(src,g),
                            sculpt_layers=(r,),spatial_objects=(profile,)))
    return c


def at(buf,x,y):return F.unpack_from(buf,4*((y+3)*7+x+3))[0]


def proposal(c,mode="guide_raise",**kw):
    if mode.startswith("guide_"):
        kw={"source_id":"rail","radius_mm":.5,"height_mm":2,**kw}
    return c.preview_sculpt_deform(mode,"model",**c.guard(),**kw)


class DesignMath(unittest.TestCase):
    def test_actual_design_rail_equal_pitch_and_no_chord_substitution(self):
        c=seed();old=c.document.drawing;p=proposal(c)
        self.assertEqual((p["source_id"],p["path_xy_mm"]),( "rail",((-2.,-1.),(2.,-1.))))
        self.assertEqual((p["changed_points"],p["changed_cells_xy"]),(5,(1,2,5,2)))
        c._commit_sculpt(p["sculpt_preview_id"]);g=c.document.drawing.height_grids[1]
        self.assertEqual([at(g.elevations,x,-1) for x in range(-3,4)],[0,2,2,2,2,2,0])
        self.assertEqual(old.height_grids[0],c.document.drawing.height_grids[0])
        p=proposal(c,"guide_lower");c._commit_sculpt(p["sculpt_preview_id"])
        self.assertEqual(c.document.drawing,old)
        for cc,kw in ((seed(),{"source_id":"arc"}),(seed(pitch=(1.,1.5)),{})):
            with self.assertRaises(WorkbenchError):proposal(cc,**kw)

    def test_sloped_extrusion_direction_finite_face_and_merge(self):
        c=seed();d=c.document.drawing;r=d.sculpt_layers[0];g=d.height_grids[1]
        kw=dict(source_id="profile",vector_xyz_mm=(1,2,4),merge="replace")
        n,out,p=deform(d,g,r,"extrude",**kw)
        self.assertEqual([at(out.elevations,*q) for q in ((-1,-1),(0,-1),(1,0),(2,1),(-2,-1),(2,0))],
                         [2,3,5.5,8,0,0])
        self.assertEqual(p["parameters"]["source_endpoints_xyz_mm"],d.spatial_objects[0].vertices)
        self.assertEqual((r.solid,r.labels),(n.solid,n.labels))
        for overrides in ({"merge":"lower"},{"vector_xyz_mm":(0,0,3)},{"source_id":"rail"},{"angle_deg":2}):
            with self.assertRaises(ValueError):deform(d,g,r,"extrude",**(kw|overrides))
        c=seed(basis=SOURCE_Z)
        with self.assertRaises(WorkbenchError):proposal(c,"extrude",**kw)

    def test_signed_rotation_fixed_edge_and_frozen_flow(self):
        for deg,sign in ((90,1),(-90,-1)):
            c=seed(flow={(1,0):7,(3,0):11});d=c.document.drawing;r=d.sculpt_layers[0]
            n,out,p=deform(d,d.height_grids[1],r,"rotate_flow",center_xy_mm=[0,0],radius_mm=3,angle_deg=deg)
            self.assertEqual([at(n.flow,*q) for q in ((0,sign),(1,0),(3,0))],[7,0,11])
            self.assertEqual((p["changed_points"],p["max_change_mm"]),(2,7))
            self.assertEqual(n.solid,r.solid);self.assertEqual(out.elevations,n.flow)

    def test_pull_anchor_fixed_perimeter_and_protected_reads(self):
        c=seed(flow={(0,0):8});d=c.document.drawing;g=d.height_grids[1];r=d.sculpt_layers[0]
        opts=dict(center_xy_mm=(0,0),target_xy_mm=(1,0),radius_mm=3)
        n,_,p=deform(d,g,r,"pull_flow",**opts)
        self.assertEqual(at(n.flow,1,0),8)
        self.assertAlmostEqual(at(n.flow,0,0),8*(1-4/9),places=5)
        self.assertEqual(at(n.flow,-2,0),0)
        # A single allowed destination may not borrow the prohibited source.
        blocked=replace(r,policy=Policy((1,0,1,0)))
        with self.assertRaises(ValueError):deform(d,g,blocked,"pull_flow",**opts)
        with self.assertRaises(ValueError):deform(d,g,r,"pull_flow",**(opts|{"radius_mm":2}))
        self.assertEqual(at(r.flow,0,0),8)

    def test_height_direction_protection_and_no_movement_of_source(self):
        c=seed(flow={(1,0):5},policy=Policy(None,"off",None,"raise"))
        p=proposal(c,"rotate_flow",center_xy_mm=(0,0),angle_deg=90,radius_mm=2)
        self.assertEqual(p["changed_points"],1)
        self.assertEqual(at(c._sculpt_ticket.candidate.sculpt_layers[0].flow,1,0),5)
        self.assertEqual(c.document.drawing.height_grids[0].elevations,bytes(196))
        with self.assertRaises(WorkbenchError):proposal(c,"rotate_flow",center_xy_mm=(0,0),angle_deg=True,radius_mm=2)


class Workflow(unittest.TestCase):
    def setUp(self):self.root=Path(self.enterContext(TemporaryDirectory()))

    def test_cancel_replace_undo_reopen_metadata(self):
        c=seed();old=c.document.drawing;a=proposal(c)["sculpt_preview_id"]
        b=proposal(c,"guide_lower")["sculpt_preview_id"];c._drop_sculpt(a)
        with self.assertRaises(WorkbenchError):c._commit_sculpt(a)
        c._commit_sculpt(b);changed=c.document.drawing
        with self.assertRaises(WorkbenchError):c.document.edit(replace(changed,sculpt_layers=old.sculpt_layers))
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old);c.redo(**c.guard())
        path=self.root/"deform.cad.json";c.save_project_as(path,**c.guard());c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing,changed)
        self.assertNotIn("_commit_sculpt",PUBLIC_TOOLS)

    def test_ipc_short_write_drops_only_producing_key_and_close(self):
        app=QApplication.instance() or QApplication([]);c=seed();s=LocalCommandServer(c,self.root)
        self.addCleanup(app.processEvents);self.addCleanup(s.close)
        class Short:
            def readAll(self):return b"{}\n"
            def write(self,b):return len(b)-1
            def disconnectFromServer(self):pass
        def call(fn):
            sock=Short();s.buffers[sock]=bytearray()
            with patch.object(s,"_execute",side_effect=fn):s._read_once(sock)
        call(lambda _:{"ok":True,"result":proposal(c)})
        self.assertIsNone(c._sculpt_ticket)
        def race(_):
            first=proposal(c);proposal(c,"guide_lower");return {"ok":True,"result":first}
        call(race);self.assertEqual(c._review_sculpt()["deform_mode"],"guide_lower")
        s.close();self.assertIsNone(c._sculpt_ticket)

    def test_mcp_enters_same_desktop_review_no_write(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=seed(w.commands);old=c.document.drawing
        async def ask():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,a:{"ok":True,"result":c.call_local(n,a,ws)}):
                return (await make_server(self.root).call_tool("preview_sculpt_deform",dict(mode="guide_raise",
                        grid_id="model",source_id="rail",radius_mm=.5,height_mm=2.,**c.guard()))).structured_content["result"]
        for cancel in (True,False):
            self.assertTrue(asyncio.run(ask())["desktop_confirmation_required"])
            dlg=open_sculpt(w,review=True);btn={x.text():x for x in dlg.findChildren(QPushButton)}
            btn["预览"].click();self.assertIs(c.document.drawing,old)
            btn["取消" if cancel else "确定"].click()
            if cancel:self.assertIsNone(c._sculpt_ticket)
        self.assertEqual(at(c.document.drawing.height_grids[1].elevations,0,-1),2)

    def test_mouse_local_center_preview_one_step_undo(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=seed(w.commands,flow={(1,0):8});old=c.document.drawing;dlg=open_deform(w)
        cb=dlg.findChild(QComboBox,"deformMode");cb.setCurrentIndex(cb.findData("rotate_flow"))
        pad=dlg.findChild(StrokePad);QTest.mouseClick(pad,Qt.MouseButton.LeftButton,pos=screen(pad.g,0,0).toPoint())
        buttons={b.text():b for b in dlg.findChildren(QPushButton)}
        buttons["预览"].click();self.assertIs(c.document.drawing,old)
        self.assertGreater(c._review_sculpt()["changed_points"],0)
        buttons["确定"].click();c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
