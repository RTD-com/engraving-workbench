"""Synthetic design only; native Windows integration, original software and scanner comparison are local."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.local_ipc import LocalCommandServer
from engraving.scan_mesh import inspect, obj_text, read_obj, rebuild, ScanRecord, MAX_TEXT
from engraving.spatial_design import Origin, SpatialObject

# Tetrahedron, deliberately missing its negative-Z base.
OPEN="v -1 0 0\nv 2 0 0\nv -1 3 0\nv -1 0 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
RECT="v -2 3 4\nv 4 3 10\nv 4 7 18\nv -2 7 12\nf 1 2 3\nf 1 3 4\n"

class Triangles(unittest.TestCase):
    def test_obj_exchange_and_no_guessed_directives(self):
        o=read_obj(OPEN,"cm","s")
        r=read_obj(obj_text(o),"mm","reader")
        self.assertEqual((r.vertices,r.faces),(o.vertices,o.faces))
        self.assertEqual(o.vertices[0],(-10,0,0))
        self.assertEqual(o.faces[0],(0,1,3))
        for t in ("mtllib external.mtl","f 1 2 3 4","f 0 1 2","f -4 -3 -2","f 1/1 2/2 3/3","vn 0 0 1",
                  "v 1e-10000 0 1","f 1 1 3"):
            with self.subTest(t=t),self.assertRaises(ValueError):read_obj(OPEN+t,"mm","s")
        for text,unit in ((OPEN,None),(OPEN,"guess"),("#"*MAX_TEXT+"v","mm")):
            with self.assertRaises(ValueError):read_obj(text,unit,"s")

    def test_cap_winding_open_volume_and_sections(self):
        o=read_obj(OPEN,"mm","open");a=inspect(o,1)
        self.assertEqual(a["boundary_loop_count"],1)
        self.assertEqual(a["boundary_edge_count"],3)
        self.assertIsNone(a["algebraic_volume_mm3"])
        self.assertEqual(a["section"]["segment_count"],3)
        self.assertEqual(a["section"]["segments_mm"][0],[(.5,0,1),(-1,0,1)])
        closed=rebuild(o,"cap","cap_triangle",(2,0,1));b=inspect(closed,1)
        self.assertEqual(b["algebraic_volume_mm3"],3.)
        self.assertEqual(b["boundary_edge_count"],0);self.assertFalse(b["physical_volume_verified"])
        self.assertEqual(a["section"],b["section"])
        self.assertEqual(inspect(closed,0)["section"]["status"],"touches_vertex_or_coplanar")
        opposite=replace(closed,faces=tuple(f[::-1] for f in closed.faces))
        self.assertEqual(inspect(opposite)["algebraic_volume_mm3"],-3.)
        for tri in ((0,3,1),(0,0,1),(0,1,True)):
            with self.assertRaises(ValueError):rebuild(o,"bad","cap_triangle",tri)

    def test_nonmanifold_edges_same_direction_and_pinches(self):
        o=read_obj(OPEN,"mm","s")
        v=o.vertices+((0,-3,2.),(0,3,-4.),)
        nm=SpatialObject("n","triangle_mesh",Origin("authored"),v,((0,1,3),(1,0,4),(0,1,5)))
        self.assertEqual(inspect(nm)["nonmanifold_edges_sample"],[(0,1)])
        with self.assertRaises(ValueError):rebuild(nm,"bad","cap_triangle",(0,1,3))
        flipped=SpatialObject("f","triangle_mesh",Origin("authored"),v,((0,1,3),(0,1,4)))
        self.assertEqual(inspect(flipped)["same_direction_edge_count"],1)
        pinched=SpatialObject("p","triangle_mesh",Origin("authored"),v,((0,1,3),(0,2,5)))
        self.assertEqual(inspect(pinched)["pinched_vertex_count"],1)

    def test_exact_weld_and_shared_midpoint(self):
        original=read_obj(RECT,"mm","r")
        split=replace(original,vertices=original.vertices+(original.vertices[0],original.vertices[2]),
                      faces=((0,1,2),(4,5,3)))
        welded=rebuild(split,"joined","weld_exact")
        self.assertEqual((welded.vertices,welded.faces),(original.vertices,original.faces))
        dense=rebuild(welded,"fine","subdivide")
        self.assertEqual((len(dense.vertices),len(dense.faces)),(9,8))
        self.assertEqual(inspect(dense)["boundary_edge_count"],8)
        with self.assertRaises(ValueError):rebuild(welded,"bad","weld_exact")

    def test_rectangular_reconstruction_not_xy_extrapolation(self):
        original=read_obj(RECT,"mm","r")
        result=rebuild(original,"grid","rect_grid",cells=(3,2))
        self.assertEqual((len(result.vertices),len(result.faces)),(12,12))
        self.assertEqual(result.vertices[5],(0,5,10))
        self.assertEqual(inspect(result)["bounds_mm"],inspect(original)["bounds_mm"])
        reverse=replace(original,faces=tuple(f[::-1] for f in original.faces))
        self.assertEqual(rebuild(reverse,"rev","rect_grid",cells=(3,2)).faces[0],result.faces[0][::-1])
        # Concave shadow, overlapping XY, open cut-out and impossible resolution must not auto-fill.
        for mesh,cells in [(replace(original,faces=original.faces[:1]),(2,2)),
                           (read_obj(OPEN,"mm","o"),(2,2)),(original,(65,1)),(original,(2,0))]:
            with self.assertRaises(ValueError):rebuild(mesh,"no","rect_grid",cells=cells)


class ScanWorkflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()));self.c=Commands()
    def add(self):
        c=self.c;r=c.preview_scan_mesh("import_obj",obj_text=OPEN,unit="cm",**c.guard())
        c._commit_scan(r["scan_preview_id"]);return r["result_id"]
    def test_source_preserved_before_after_undo_reopen_and_no_export_overwrite(self):
        c=self.c;key=self.add();old=c.document.drawing
        r=c.preview_scan_mesh("cap_triangle",source_id=key,indices=(0,1,2),section_z_mm=10,**c.guard())
        self.assertIs(c.document.drawing,old);c._commit_scan(r["scan_preview_id"])
        new=c.document.drawing;self.assertEqual(new.spatial_objects[0],old.spatial_objects[0])
        result=r["result_id"];self.assertEqual(r["after"]["algebraic_volume_mm3"],3000)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
        c.redo(**c.guard());self.assertEqual(c.document.drawing,new)
        target=self.root/"exchange.obj";c._export_scan_obj(result,target,**c.guard())
        data=target.read_text("utf-8")
        expected=new.spatial_objects[1]
        self.assertEqual(read_obj(data,"mm","other").faces,expected.faces)
        with self.assertRaises(WorkbenchError):c._export_scan_obj(result,target,**c.guard())
        self.assertEqual(data,target.read_text("utf-8"))
        # Remove original and its provenance entry; frozen repair evidence still opens with the original absent.
        c.document.edit(replace(new,spatial_objects=(expected,),scan_history=new.scan_history[1:]))
        path=self.root/"repair.cad.json";c.save_project_as(path,**c.guard())
        c.open_project(path,**c.guard());read=c.inspect_scan_mesh(result,c.document.id,section_z_mm=10)
        self.assertEqual((read["source_state"],read["before"]["section"]),("missing",r["before"]["section"]))
        d=c.document.drawing
        bad=ScanRecord("bogus","import_obj",RECT,"mm")
        with self.assertRaises(WorkbenchError):c.document.edit(replace(d,scan_history=(bad,)))
        self.assertIs(c.document.drawing,d)
        pack=json.loads(path.read_text("utf-8"));self.assertEqual(pack["schema_version"],40)
        for v,base in ((39,32),(40,31),(40,True)):
            corrupt=dict(pack,schema_version=v,scan_mesh_base_schema_version=base)
            path.write_text(json.dumps(corrupt),encoding="utf-8")
            with self.assertRaises(WorkbenchError):c.open_project(path,**c.guard())

    def test_rejected_preview_invalidates_its_own_candidate(self):
        c=self.c;key=self.add();old=c.document.drawing
        r=c.preview_scan_mesh("cap_triangle",source_id=key,indices=(0,1,2),**c.guard())
        with self.assertRaises(WorkbenchError):c.preview_scan_mesh("cap_triangle",source_id=key,indices=(0,1,3),**c.guard())
        with self.assertRaises(WorkbenchError):c._commit_scan(r["scan_preview_id"])
        self.assertIs(c.document.drawing,old)

    def test_failed_ipc_delivery_withdraws_only_own_ticket_and_close_clears_current(self):
        # Exercise the actual listener response cleanup, not merely the ticket helper.
        app=QApplication.instance() or QApplication([])
        c=self.c;server=LocalCommandServer(c,self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(lambda:server.close() if server.server.isListening() else None)

        class ShortWrite:
            def readAll(self): return b"{}\n"
            def write(self,raw): return len(raw)-1
            def disconnectFromServer(self): pass

        def dispatch(result):
            sock=ShortWrite();server.buffers[sock]=bytearray()
            with patch.object(server,"_execute",side_effect=result):
                server._read_once(sock)
            self.assertNotIn(sock,server.buffers)

        def propose():
            return c.preview_scan_mesh("import_obj",obj_text=OPEN,unit="mm",**c.guard())
        first=propose()
        dispatch(lambda _:{"ok":True,"result":first})
        self.assertIsNone(c._scan_ticket)
        with self.assertRaises(WorkbenchError):c._commit_scan(first["scan_preview_id"])

        def late_response(_):
            gone=propose()
            propose()  # a newer visible proposal was made reentrantly
            return {"ok":True,"result":gone}
        dispatch(late_response)
        self.assertIsNotNone(c._scan_ticket)
        latest=c._scan_ticket.key
        self.assertEqual(c._review_scan()["scan_preview_id"],latest)
        server.close()
        self.assertIsNone(c._scan_ticket)
        with self.assertRaises(WorkbenchError):c._commit_scan(latest)
        self.assertFalse(c.document.drawing.spatial_objects)

    def test_obj_export_rechecks_snapshot_before_publication(self):
        from engraving import storage
        c=self.c;key=self.add()
        target=self.root/"stale.obj"
        original=storage._atomic_write

        def revise_after_serialization(path,writer,**kwargs):
            def changed(stream):
                writer(stream)
                c.undo(**c.guard())
            return original(path,changed,**kwargs)

        with patch.object(storage,"_atomic_write",side_effect=revise_after_serialization):
            with self.assertRaises(WorkbenchError):
                c._export_scan_obj(key,target,**c.guard())
        self.assertFalse(target.exists())

    def test_remote_preview_desktop_confirms_and_inspection_detaches(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root);self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=w.commands
        async def remote():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":c.call_local(n,data,ws)}):
                response=await make_server(self.root).call_tool("preview_scan_mesh",
                                    {"mode":"import_obj","obj_text":OPEN,"unit":"cm",**c.guard()})
                return response.structured_content["result"]
        r=asyncio.run(remote());self.assertFalse(c.document.drawing.spatial_objects)
        self.assertNotIn("_commit_scan",PUBLIC_TOOLS);self.assertNotIn("_export_scan_obj",PUBLIC_TOOLS)
        action=next(a for a in w.actions() if a.text()=="复核网格候选…");action.trigger()
        dlg=w._operation_form;b={b.text():b for b in dlg.findChildren(QPushButton)}
        b["预览"].click();b["确定"].click()
        self.assertEqual(c.document.drawing.spatial_objects[-1].id,r["result_id"])
        from engraving.scan_mesh_panel import open_inspection
        panel=open_inspection(w);self.assertTrue(panel.info.text());panel.reject()
        self.assertIsNone(panel.conn);w._document_refreshed.emit()
