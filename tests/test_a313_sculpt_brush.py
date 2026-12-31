"""Public synthetic A313 contracts only; not a Windows/JDPaint acceptance report."""
import asyncio
from dataclasses import replace
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.height_grid import HeightGrid, SOURCE_Z
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.sculpt_brush import stroke
from engraving.sculpt_brush_panel import StrokePad, open_brush, screen
from engraving.sculpt_layers import F, Policy, initialize


def source(heights=(0.,)*10, nx=5, ny=2, colors=None):
    return HeightGrid("source","synthetic uneven pitch",nx,ny,(-4.,2.),(2.,3.),
                      pack("<"+"f"*len(heights),*heights),colors)


def layers(g=None):
    return initialize(g or source(),"model")


def values(layer):
    return [v for (v,) in F.iter_unpack(layer)]


class BrushMath(unittest.TestCase):
    def test_unequal_pitch_negative_origin_continuous_non_accumulating_path(self):
        rec,g=layers();a=(-4.,2.);b=(4.,2.)
        n,out,report=stroke(g,rec,"raise",[a,b],1,0.5,4)
        self.assertEqual(values(out.elevations),[2.]*5+[0.]*5)
        self.assertEqual(report["changed_cells_xy"],(0,0,4,0))
        self.assertEqual((report["covered_points"],report["changed_points"],report["max_change_mm"]),(5,5,2))
        for path in ([a,a,(0,2),b,b],[b,a],[a,b,a]):
            self.assertEqual(stroke(g,rec,"raise",path,1,0.5,4)[:2],(n,out))
        self.assertEqual(n.solid,rec.solid);self.assertEqual(n.labels,rec.labels)
        self.assertEqual((g.z_basis,out.z_basis,out.z_datum_mm),(SOURCE_Z,SOURCE_Z,None))
        self.assertEqual(stroke(out,n,"lower",[a,b],1,0.5,4)[:2],(rec,g))

    def test_single_dab_radial_falloff_edge_and_clip(self):
        rec,g=layers();_,out,rep=stroke(g,rec,"raise",[(0,2)],4,1,8)
        self.assertEqual(values(out.elevations)[:5],[0.,4.,8.,4.,0.])
        self.assertEqual(values(out.elevations)[7],2.)
        self.assertEqual(rep["changed_points"],6)
        _,partial,_=stroke(g,rec,"lower",[(-20,2),(-2,2)],1,1,1)
        self.assertEqual(values(partial.elevations),[-1.,-1.,0.,0.,0.]+[0.]*5)

    def test_masks_unknown_bytes_height_direction_and_immutable_neighborhood(self):
        g0=source((10,0,20),3,1,bytes((2,3,4,2,3,4,6,7,8)))
        rec,g=layers(g0)
        xy=[(-4,2),(0,2)]
        n,out,_=stroke(g,rec,"smooth",xy,1,1)
        self.assertEqual(values(out.elevations),[0.,15.,0.])
        p=replace(rec,policy=Policy((-4,2,0,2),"inside",(2,3,4),"raise"))
        n,out,_=stroke(g,p,"smooth",xy,1,1)
        self.assertEqual(values(out.elevations),[10.,10.,20.])
        self.assertEqual(n.flow[:4]+n.flow[8:],p.flow[:4]+p.flow[8:])
        self.assertEqual((n.solid,n.labels),(p.solid,p.labels))
        blank,bg=layers()
        with self.assertRaises(ValueError):stroke(bg,replace(blank,policy=Policy(None,"outside",(0,0,0),"both")),"raise",xy,2,1,1)
        self.assertEqual(values(g0.elevations),[10.,0.,20.])

    def test_invalid_input_budget_and_no_effect_leave_original_intact(self):
        rec,g=layers();args=("raise",[(-4,2)],1.,1.,2.)
        bad=[("smooth",[(-4,2)],1,1,2),("raise",[],1,1,2),("lower",[(0,2)]*257,1,1,2),
             ("unknown",[(0,2)],1,1,2),("raise",[(0,2)],False,1,2),("raise",[(0,2)],1,0,2),
             ("raise",[(float("nan"),2)],1,1,2),("raise",[(99,100)],1,1,2),("raise",[(0,2)],1,1,None)]
        for a in bad:
            with self.subTest(a=a[:1]),self.assertRaises(ValueError):stroke(g,rec,*a)
        with patch("engraving.sculpt_brush.MAX_VISITS",1),self.assertRaises(ValueError):stroke(g,rec,*args)
        self.assertEqual(rec.flow,bytes(40));self.assertEqual(g.elevations,bytes(40))

    def test_fractional_quantization_and_unrepresentable_layer_difference(self):
        rec,g=layers();_,out,_=stroke(g,rec,"raise",[(-4,2)],1,1,0.1)
        self.assertEqual(out.elevations[:4],F.pack(.1))
        # Old solid is huge; legal opposite-signed target but no float32
        # flow can exactly represent that target minus the fixed solid.
        rec,g=layers(source((2**40,),1,1))
        with self.assertRaises(ValueError):stroke(g,rec,"lower",[(-4,2)],1,1,2**40+1)
        self.assertEqual(rec.solid,g.elevations)


class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
    def seed(self,c):
        src=source();r,g=layers(src)
        c.document.edit(replace(c.document.drawing,height_grids=(src,g),sculpt_layers=(r,)))
    def new(self,c,mode="raise"):
        return c.preview_sculpt_brush(mode,"model",[(-4,2),(4,2)],1,.5,**c.guard(),height_mm=4)

    def test_one_undo_redo_source_reopen_and_metadata_only_rejection(self):
        c=Commands();self.seed(c);old=c.document.drawing
        p=self.new(c);self.assertIs(c.document.drawing,old)
        c._commit_sculpt(p["sculpt_preview_id"]);changed=c.document.drawing
        self.assertEqual(changed.height_grids[0],source())
        self.assertEqual(values(changed.sculpt_layers[0].flow),[2.]*5+[0.]*5)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
        c.redo(**c.guard());self.assertEqual(c.document.drawing,changed)
        with self.assertRaises(WorkbenchError):
            c.document.edit(replace(changed,sculpt_layers=old.sculpt_layers))
        self.assertIs(c.document.drawing,changed)
        fn=self.root/"brush.cad.json";c.save_project_as(fn,**c.guard());c.open_project(fn,**c.guard())
        self.assertEqual(c.document.drawing.sculpt_layers,changed.sculpt_layers)
        self.assertEqual(c.document.drawing.height_grids,changed.height_grids)

    def test_short_reply_cannot_withdraw_newer_layer_or_brush_candidate(self):
        app=QApplication.instance() or QApplication([]);c=Commands();self.seed(c)
        s=LocalCommandServer(c,self.root)
        self.addCleanup(app.processEvents);self.addCleanup(lambda:s.close() if s.server.isListening() else None)
        class Short:
            def readAll(self):return b"{}\n"
            def write(self,b):return len(b)-1
            def disconnectFromServer(self):pass
        def request(action):
            sock=Short();s.buffers[sock]=bytearray()
            with patch.object(s,"_execute",side_effect=action):s._read_once(sock)
        request(lambda _:{"ok":True,"result":self.new(c)})
        self.assertIsNone(c._sculpt_ticket)
        def older(_):
            first=self.new(c);self.new(c,"lower");return {"ok":True,"result":first}
        request(older);live=c._sculpt_ticket.key
        self.assertEqual(c._review_sculpt(live)["brush_mode"],"lower")
        s.close();self.assertIsNone(c._sculpt_ticket)
        with self.assertRaises(WorkbenchError):c._commit_sculpt(live)

    def test_latest_brush_rejects_stale_and_failed_after_supersession(self):
        c=Commands();self.seed(c);key=self.new(c)["sculpt_preview_id"]
        layer=c.preview_sculpt_layers("configure","model",**c.guard(),box=(-2,2,2,2),color_mode="off",height_mode="both")
        with self.assertRaises(WorkbenchError):c._commit_sculpt(key)
        self.assertEqual(c._review_sculpt()["sculpt_preview_id"],layer["sculpt_preview_id"])
        bad=self.new(c)["sculpt_preview_id"]
        with self.assertRaises(WorkbenchError):c.preview_sculpt_brush("raise","model",[],1,1,**c.guard(),height_mm=2)
        with self.assertRaises(WorkbenchError):c._commit_sculpt(bad)

    def test_external_preview_cancel_then_manual_confirmation(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands;self.seed(c);old=c.document.drawing
        async def propose():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:{"ok":True,"result":c.call_local(n,data,ws)}):
                r=await make_server(self.root).call_tool("preview_sculpt_brush",dict(mode="raise",grid_id="model",
                        path_xy_mm=[[-4,2],[4,2]],radius_mm=1,strength=.5,height_mm=4,**c.guard()))
                return r.structured_content["result"]
        action=next(a for a in w.actions() if a.text()=="复核雕塑分层候选…")
        for cancel in (True,False):
            self.assertEqual(asyncio.run(propose())["changed_points"],5)
            action.trigger();dlg=w._operation_form
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            buttons["预览"].click();self.assertIs(c.document.drawing,old)
            buttons["取消" if cancel else "确定"].click()
            if cancel:self.assertIsNone(c._sculpt_ticket)
        self.assertNotIn("_commit_sculpt",PUBLIC_TOOLS)
        self.assertEqual(values(c.document.drawing.height_grids[1].elevations),[2.]*5+[0.]*5)

    def test_cancel_unpreviewed_review_does_not_clear_replacement(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands;self.seed(c);self.new(c)
        from engraving.sculpt_layer_panel import open_sculpt
        dlg=open_sculpt(w,review=True);dlg.reject();self.assertIsNone(c._sculpt_ticket)
        self.new(c);dlg=open_sculpt(w,review=True)
        newer=self.new(c,"lower")["sculpt_preview_id"];dlg.reject()
        self.assertEqual(c._review_sculpt()["sculpt_preview_id"],newer)

    def test_native_mouse_press_drag_release_requires_separate_confirmation(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands;self.seed(c);old=c.document.drawing;dlg=open_brush(w)
        pad=dlg.findChild(StrokePad);g=old.height_grids[1]
        a=screen(g,-4,2).toPoint();b=screen(g,4,2).toPoint()
        QTest.mousePress(pad,Qt.MouseButton.LeftButton,pos=a)
        QTest.mouseMove(pad,b);QTest.mouseRelease(pad,Qt.MouseButton.LeftButton,pos=b)
        self.assertFalse(pad.dragging);self.assertGreaterEqual(len(pad.path),2)
        buttons={q.text():q for q in dlg.findChildren(QPushButton)}
        buttons["预览"].click();self.assertIs(c.document.drawing,old)
        self.assertEqual(c._review_sculpt()["changed_points"],5)
        buttons["确定"].click();self.assertNotEqual(c.document.drawing,old)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
