"""Public synthetic geometry; ordinary desktop and registered read-only tool."""
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
import unittest
from dataclasses import replace
from struct import pack
from unittest.mock import patch
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from engraving.document import Drawing
from engraving.height_grid import DESIGN_Z, HeightGrid
from engraving.spatial_design import Origin, SpatialObject
from engraving.spatial_view import Frame, Piece, clip, scene
import test_a206_node_mouse as ui


def triangle(key, zs):
    return SpatialObject(key,"triangle_mesh",Origin("authored"),
                         tuple((x,y,z) for (x,y),z in zip(((-4,-3),(4,-3),(0,4)),zs)),
                         ((0,1,2),))


class SpatialViewMath(unittest.TestCase):
    def test_surface_depth_is_sampled_at_hit_not_triangle_centroid(self):
        world=Drawing(spatial_objects=(triangle("slope",(-4,4,0)),triangle("flat",(0,0,0))))
        parts,missing=scene(world)
        self.assertEqual(missing,[])
        frame=Frame(parts,120,120,(0,0,0),6,0,90,True,selected="slope")
        for x,first in [(45,"flat"),(75,"slope")]:
            hits=frame.hits(x,70)
            self.assertEqual(hits[0][0],first)
            self.assertGreater(hits[0][2],hits[1][2])
        self.assertGreater(int(frame.image[70,75,0]),int(frame.image[70,75,2]))
        self.assertLess(int(frame.image[70,45,0]),int(frame.image[70,45,2]))

    def test_cut_keeps_intersections_and_does_not_fill_wireframe(self):
        verts=triangle("slope",(-4,4,0)).vertices
        clipped=clip(verts,1.)
        self.assertEqual(len(clipped),2)
        self.assertTrue(all(p[2]<=1 for face in clipped for p in face))
        self.assertEqual(clip(((0,0,2.),(4,0,-2.)),0.),[((2.,0.,0.),(4,0,-2.))])
        row=[Piece("p","triangle_mesh",verts)]
        solid=Frame(row,120,120,(0,0,0),6,0,90,True,cut=0)
        self.assertTrue(solid.hits(45,70))
        self.assertFalse(solid.hits(75,70))
        wire=Frame(row,120,120,(0,0,0),6,0,90,False)
        self.assertFalse(wire.hits(60,60))

    def test_projection_inverse_and_deterministic_equal_depth(self):
        key=Piece("b","point",((6.,-2.,3.),))
        f=Frame([key,replace(key,key="a")],120,100,(6.,-2.,3.),10,42,-21,True)
        self.assertEqual([h[0] for h in f.hits(60,50)],["a","b"])
        np.testing.assert_allclose(f.pivot(60,50,0),(6,-2,3))
        p=np.array((7.,1.,4.))
        x,y,z=(p-f.center) @ f.axes.T
        np.testing.assert_allclose(f.pivot(60+x*f.scale,50-y*f.scale,z),p)

    def test_grid_row_order_and_unknown_z_never_implicitly_placed(self):
        g=HeightGrid("a","g",3,2,(-2.,4.),(.5,2.),pack("<6f",1,2,3,4,5,6))
        known=replace(g,id="b",z_basis=DESIGN_Z,z_datum_mm=12.)
        parts,missing=scene(Drawing(height_grids=(g,known)))
        self.assertEqual(missing,["a"])
        self.assertEqual(len(parts),4)
        self.assertIn((-1.,6.,6.),[v for p in parts for v in p.vertices])

    def test_render_budget_is_fail_closed_not_partial_pick(self):
        with patch("engraving.spatial_view.MAX_BOX_PIXELS",4),self.assertRaises(ValueError):
            Frame([Piece("point","point",((0.,0.,0.),))],80,80,(0,0,0),3,0,90,True)


class SpatialInspectMouse(unittest.TestCase):
    setUpClass=classmethod(ui.NodeMouseTests.setUpClass.__func__)
    setUp=ui.NodeMouseTests.setUp
    tool=ui.NodeMouseTests.tool

    def external_selection(self, doc):
        from engraving.local_ipc import LocalCommandServer
        listener=LocalCommandServer(self.c,self.workspace,self.w)
        self.addCleanup(listener.close)
        env=dict(os.environ,PYTHONUTF8="1",PYTHONIOENCODING="utf-8")
        env["PYTHONPATH"]=str(Path(__file__).resolve().parents[1]/"src")+os.pathsep+env.get("PYTHONPATH","")
        code=("import asyncio,json,sys; from pathlib import Path; "
              "from engraving.mcp_bridge import make_server; "
              "r=asyncio.run(make_server(Path(sys.argv[1])).call_tool('get_selection',{'document_id':sys.argv[2]})); "
              "print(json.dumps(r.structured_content,ensure_ascii=True))")
        with subprocess.Popen([sys.executable,"-c",code,str(self.workspace),doc.id],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",env=env) as proc:
            deadline=monotonic()+25
            while proc.poll() is None and monotonic()<deadline:
                self.app.processEvents()
                sleep(.002)
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
                self.fail("独立 SDK/IPC 回读超时")
            out,err=proc.communicate()
        self.assertEqual(proc.returncode,0,err or out)
        reply=json.loads(out.strip().splitlines()[-1])
        self.assertTrue(reply["ok"],reply.get("error"))
        return reply["result"]

    def test_menu_mouse_overlap_registered_readback_and_revision_invalidation(self):
        doc=self.c.document
        doc.edit(replace(doc.drawing,spatial_objects=(triangle("low",(0,0,0)),triangle("high",(1,1,1)))))
        self.w.refresh()
        saved=doc.drawing
        revision=doc.revision
        view=next(a.menu() for a in self.w.menuBar().actions() if a.text()=="视图")
        next(a for a in view.actions() if a.text()=="三维设计观察…").trigger()
        self.app.processEvents()
        panel=self.w._spatial_view_dialog
        self.assertTrue(panel.isVisible())
        panel.change_preset(1)
        vp=panel.canvas
        where=QPoint(vp.width()//2,vp.height()//2)
        def read():
            return self.tool("get_selection",{"document_id":doc.id})
        QTest.mouseClick(vp,Qt.MouseButton.LeftButton,pos=where)
        self.assertEqual(read()["spatial_view_selection"]["id"],"high")
        QTest.mouseClick(vp,Qt.MouseButton.RightButton,pos=where)
        row=self.external_selection(doc)
        self.assertEqual(row["spatial_view_selection"],dict(id="low",kind="triangle_mesh",
                         depth_rank=2,hit_object_count=2,read_only=True))
        self.assertEqual([e["id"] for e in row["entities"]],[self.id])
        self.assertIs(doc.drawing,saved)
        self.assertEqual(doc.revision,revision)
        self.c.undo(**self.c.guard())
        self.assertNotIn("spatial_view_selection",read())
        panel.close()
