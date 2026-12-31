"""Synthetic A312 only; no private material, acceptance, brush or machine."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, Entity, WorkbenchError
from engraving.geometry import Line
from engraving.height_grid import HeightGrid, SOURCE_Z
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.sculpt_layers import F, MAX_POINTS, Policy, initialize, read_rows, update


def grid(colors=True):
    return HeightGrid("source","non-square",3,2,(-2.,4.),(2.,3.),
                      pack("<6f",-0.,3.,-2.,4.,8.,6.),
                      bytes((1,2,3, 2,3,4, 1,2,3, 2,3,4, 1,2,3, 2,3,4)) if colors else None)


class Protection(unittest.TestCase):
    def test_known_and_unknown_color_inside_outside_and_boundary(self):
        g=grid();r,out=initialize(g,"sculpt")
        self.assertEqual(out.elevations,g.elevations)
        self.assertEqual((out.z_basis,out.z_datum_mm),(SOURCE_Z,None))
        inside=Policy((-2,4,0,7),"inside",(1,2,3),"both")
        self.assertEqual([i for i in range(6) if inside.allows(out,r.labels,i)],[0,4])
        outside=replace(inside,color_mode="outside")
        self.assertEqual([i for i in range(6) if outside.allows(out,r.labels,i)],[1,3])
        blank,uncolored=initialize(grid(False),"other")
        self.assertFalse(any(outside.allows(uncolored,blank.labels,i) for i in range(6)))
        painted,_,n=update(uncolored,blank,"mark_color",swatch=[0,0,0])
        self.assertEqual(n,6)
        self.assertTrue(outside.allows(uncolored,painted.labels,1))
        self.assertEqual(uncolored.color_triplets,None)
        self.assertEqual(uncolored.elevations,grid(False).elevations)

    def test_independent_byte_protection_freeze_thaw_direction(self):
        g=grid();r,out=initialize(g,"s")
        r,out,_=update(out,r,"configure",policy=Policy((-2,4,0,7),"inside",(1,2,3),"raise"))
        with self.assertRaises(ValueError):update(out,r,"set_sample",cell=[0,1],height_mm=20,target="flow")
        with self.assertRaises(ValueError):update(out,r,"set_sample",cell=[1,1],height_mm=4,target="composite")
        r2,o2,n=update(out,r,"set_sample",cell=[1,1],height_mm=11,target="composite")
        self.assertEqual(n,1);self.assertEqual(F.unpack_from(r2.flow,16)[0],3)
        self.assertEqual(r.solid,r2.solid)
        self.assertEqual(o2.elevations[:16]+o2.elevations[20:],g.elevations[:16]+g.elevations[20:])
        with self.assertRaises(ValueError):update(o2,r2,"erase_flow")
        frozen,fr,_=update(o2,r2,"solidify")
        self.assertEqual(fr.elevations,o2.elevations);self.assertEqual(frozen.flow,bytes(24))
        split,fl,_=update(fr,frozen,"liquefy")
        self.assertEqual(fl.elevations,fr.elevations);self.assertEqual(F.unpack_from(split.solid,16)[0],0)
        self.assertEqual(F.unpack_from(split.flow,16)[0],11)
        low,_,_=update(fl,split,"configure",policy=replace(split.policy,height_mode="lower"))
        erased,o3,_=update(fl,low,"erase_flow")
        self.assertEqual(F.unpack_from(o3.elevations,16)[0],0)
        self.assertEqual(erased.solid,low.solid)
        self.assertEqual(g.elevations,grid().elevations)

    def test_refuse_malformed_or_inexact_models(self):
        r,g=initialize(grid(),"s")
        for kw in (dict(cell=[False,1],height_mm=1,target="flow"),dict(cell=[2,0],height_mm=0,target="flow"),
                   dict(cell=[0,1],height_mm=.1,target="composite"),dict(cell=[0,1],height_mm=5,target="solid")):
            with self.subTest(kw=kw),self.assertRaises(ValueError):update(g,r,"set_sample",**kw)
        tall=replace(grid(),elevations=pack("<6f",2**100,0,0,0,0,0))
        rt,gt=initialize(tall,"tall")
        with self.assertRaises(ValueError):update(gt,rt,"set_sample",cell=[0,0],height_mm=1,target="flow")
        for row in (dict(r.wire(),nx=True),dict(r.wire(),nx=MAX_POINTS+1),dict(r.wire(),solid=""),
                    dict(r.wire(),policy={"height_mode":"both"}),dict(r.wire(),source_hash="bad")):
            with self.assertRaises(ValueError):read_rows([row])
        for kw in (dict(box=[1,2,0,3]),dict(color_mode="outside"),dict(color_mode="inside",color=[2,True,4])):
            with self.assertRaises(ValueError):Policy(**kw)
        with self.assertRaises(ValueError):replace(r,labels=b"\0\1\0\0"+r.labels[4:])


class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()));self.c=Commands()
        self.seed(self.c)
    @staticmethod
    def seed(c):
        c.document.edit(replace(c.document.drawing,height_grids=(grid(),)))
    def step(self,mode,k,**kwargs):
        c=self.c;o=c.preview_sculpt_layers(mode,k,**kwargs,**c.guard())
        c._commit_sculpt(o["sculpt_preview_id"]);return o["result_id"]
    def test_readback_undo_range_and_metadata_validation(self):
        c=self.c;k=self.step("initialize","source")
        c.document.edit(replace(c.document.drawing,entities=(Entity("line",Line((-2,4),(0,7))),)))
        self.step("configure",k,range_entity_id="line",color_mode="inside",color=[1,2,3],height_mode="both")
        old=c.document.drawing
        self.step("set_sample",k,cell=[1,1],height_mm=2,target="flow")
        changed=c.document.drawing
        self.assertEqual(changed.height_grids[0],grid())
        def values(layer):return [t["height_mm"] for t in c.inspect_sculpt_layers(c.document.id,k,layer=layer)["samples"]]
        self.assertEqual(values("solid"),[-0.,3.,-2.,4.,8.,6.])
        self.assertEqual(values("composite"),[-0.,3.,-2.,4.,10.,6.])
        self.assertEqual(values("flow"),[0,0,0,0,2,0])
        self.assertEqual(c.document.drawing,changed)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
        c.redo(**c.guard());self.assertEqual(c.document.drawing,changed)
        r=changed.sculpt_layers[0]
        with self.assertRaises(WorkbenchError):c.document.edit(replace(changed,sculpt_layers=(replace(r,flow=bytes(24)),)))
        self.assertIs(c.document.drawing,changed)
        c.document.edit(replace(changed,height_grids=changed.height_grids[1:]))
        path=self.root/"layers.cad.json";c.save_project_as(path,**c.guard());c.open_project(path,**c.guard())
        q=c.inspect_sculpt_layers(c.document.id,k,offset=3,limit=2)
        self.assertEqual((q["source_state"],q["next_offset"],q["policy"]["box"]),("missing",5,(-2.,4.,0.,7.)))
        self.assertEqual([p["editable_area"] for p in q["samples"]],[False,True])
        data=json.loads(path.read_text("utf-8"))
        self.assertEqual(data["schema_version"],41)
        for corrupt in (dict(data,schema_version=32),dict(data,sculpt_base_schema_version=True),dict(data,sculpt_layers=[])):
            path.write_text(json.dumps(corrupt),"utf-8")
            with self.assertRaises(WorkbenchError):c.open_project(path,**c.guard())
        self.assertEqual(values("composite")[4],10)

    def test_failed_request_stale_ticket_cannot_apply(self):
        c=self.c;p=c.preview_sculpt_layers("initialize","source",**c.guard());old=c.document.drawing
        with self.assertRaises(WorkbenchError):c.preview_sculpt_layers("initialize","source",color_mode="off",**c.guard())
        with self.assertRaises(WorkbenchError):c._commit_sculpt(p["sculpt_preview_id"])
        self.assertIs(c.document.drawing,old)
        p=c.preview_sculpt_layers("initialize","source",**c.guard())
        c.document.edit(replace(old,height_grids=()))
        with self.assertRaises(WorkbenchError):c._commit_sculpt(p["sculpt_preview_id"])

    def test_short_socket_write_only_withdraws_matching_ticket_and_close(self):
        app=QApplication.instance() or QApplication([]);c=self.c
        server=LocalCommandServer(c,self.root);self.addCleanup(app.processEvents)
        self.addCleanup(lambda:server.close() if server.server.isListening() else None)
        class Short:
            def readAll(self):return b"{}\n"
            def write(self,b):return len(b)-1
            def disconnectFromServer(self):pass
        def simulate(make):
            socket=Short();server.buffers[socket]=bytearray()
            with patch.object(server,"_execute",side_effect=make):server._read_once(socket)
        def new():return c.preview_sculpt_layers("initialize","source",**c.guard())
        simulate(lambda _:{"ok":True,"result":new()})
        self.assertIsNone(c._sculpt_ticket)
        def late(_):
            first=new();new();return {"ok":True,"result":first}
        simulate(late);self.assertIsNotNone(c._sculpt_ticket)
        key=c._sculpt_ticket.key;server.close();self.assertIsNone(c._sculpt_ticket)
        with self.assertRaises(WorkbenchError):c._commit_sculpt(key)

    def test_mcp_candidate_is_consumed_only_on_desktop_and_view_is_passive(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands;self.seed(c)
        async def preview():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:{"ok":True,"result":c.call_local(n,data,ws)}):
                response=await make_server(self.root).call_tool("preview_sculpt_layers",{"mode":"initialize","grid_id":"source",**c.guard()})
                return response.structured_content["result"]
        p=asyncio.run(preview());self.assertFalse(c.document.drawing.sculpt_layers);self.assertNotIn("_commit_sculpt",PUBLIC_TOOLS)
        next(a for a in w.actions() if a.text()=="复核雕塑分层候选…").trigger()
        dlg=w._operation_form;buttons={b.text():b for b in dlg.findChildren(QPushButton)}
        buttons["预览"].click();buttons["确定"].click()
        self.assertEqual(c.document.drawing.sculpt_layers[0].grid_id,p["result_id"])
        from engraving.sculpt_layer_panel import open_inspection
        panel=open_inspection(w);rev=c.document.revision;current=c.document.drawing
        for i in [0,1,2]:
            panel.layer.setCurrentIndex(i);self.assertTrue(panel.info.text())
            self.assertEqual(c.document.revision,rev);self.assertIs(c.document.drawing,current)
        panel.reject();self.assertIsNone(panel.conn);w._document_refreshed.emit()
