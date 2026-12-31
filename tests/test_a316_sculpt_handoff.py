"""Synthetic handoff boundaries; actual installed desktop/IPC and 5.21 remain local."""
import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QPlainTextEdit
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Line
from engraving.height_grid import SOURCE_Z, HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.sculpt_handoff_panel import open_handoff
from engraving.sculpt_layer_panel import open_sculpt
from engraving.sculpt_layers import F,Policy,initialize


def seed(c=None,policy=Policy()):
    c=c or Commands()
    src=HeightGrid("raw","design",3,2,(-1.,2.),(2.,3.),b"".join(F.pack(x) for x in [2,4,8,6,9,0]),
                   z_basis=SOURCE_Z,z_datum_mm=None)
    a,g=initialize(src,"a");b,h=initialize(src,"b")
    c.document.edit(replace(c.document.drawing,height_grids=(src,g,h),sculpt_layers=(replace(a,policy=policy),b)))
    return c


def args(c,**overrides):
    s=c.inspect_sculpt_handoff(c.document.id)
    return dict(c.guard(),selection_epoch=s["selection_epoch"],scope_generation=s["scope_generation"],
                grid_id="a",layer="flow",box_xy_mm=[1,2,3,5],start_xy_mm=[-1,2],end_xy_mm=[3,2],samples=5)|overrides


def select(c,**kw):return c.select_sculpt_handoff(**args(c,**kw))["opened_sculpt_scope_id"]


def prev(c,key,cell=(0,1),z=7):
    return c.preview_sculpt_handoff(**c.guard(),scope_id=key,cell=cell,target_height_mm=z)


class SelectionAndReports(unittest.TestCase):
    def test_explicit_flow_vs_composite_and_reverse_interpolation(self):
        for layer,before,after,expected_composite in (("flow",[0]*5,[0,3.5,7,3.5,0],11),
                                                   ("composite",[8,6,4,3,2],[8,7.5,7,4.5,2],7)):
            c=seed();old=c.document.drawing
            kw={"start_xy_mm":[3,2],"end_xy_mm":[-1,2]} if layer=="composite" else {}
            key=select(c,layer=layer,**kw);p=prev(c,key)
            rows=p["section_report"];self.assertEqual([r["before_mm"] for r in rows],before)
            self.assertEqual([r["after_mm"] for r in rows],after)
            self.assertEqual([r["delta_mm"] for r in rows],[y-x for x,y in zip(before,after)])
            self.assertEqual([r["distance_mm"] for r in rows],[0,1,2,3,4])
            self.assertIs(c.document.drawing,old);self.assertTrue(p["desktop_confirmation_required"])
            c._commit_sculpt(p["sculpt_preview_id"]);new=c.document.drawing
            self.assertEqual(F.unpack_from(new.height_grids[1].elevations,4)[0],expected_composite)
            self.assertEqual(new.height_grids[1].elevations[:4]+new.height_grids[1].elevations[8:],
                             old.height_grids[1].elevations[:4]+old.height_grids[1].elevations[8:])
            self.assertEqual(new.sculpt_layers[0].solid,old.sculpt_layers[0].solid)
            self.assertEqual(new.sculpt_layers[0].labels,old.sculpt_layers[0].labels)
            self.assertIs(new.height_grids[0],old.height_grids[0]);self.assertIs(new.height_grids[2],old.height_grids[2])
            self.assertIsNone(c.inspect_sculpt_handoff(c.document.id)["scope"])
            c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
            c.redo(**c.guard());self.assertEqual(c.document.drawing,new)

    def test_source_color_2d_fill_mask_and_solid_are_not_height_authority(self):
        c=seed(policy=Policy(color_mode="inside",color=(1,2,3)))
        for invalid in ({"grid_id":"raw"},{"grid_id":"absent"},{"layer":"color"},{"layer":"fill"},
                        {"samples":1},{"samples":True},{"box_xy_mm":[-5,0,5,5]},
                        {"start_xy_mm":[20,20],"end_xy_mm":[40,40]}):
            with self.assertRaises(WorkbenchError):select(c,**invalid)
        solid=select(c,layer="solid");base=c.document.drawing
        with self.assertRaises(WorkbenchError):prev(c,solid)
        flow=select(c)
        with self.assertRaises(WorkbenchError):prev(c,flow)  # unknown protected swatch
        plain=seed();scope=select(plain)
        for cell,z in (((0,0),4),((0,1),True),((0,1),[1,2,3])):
            with self.assertRaises(WorkbenchError):prev(plain,scope,cell,z)
        self.assertIs(c.document.drawing,base)

    def test_scope_aba_rejects_old_selection_and_old_confirmation(self):
        c=seed();snapshot=args(c);a=select(c);p=prev(c,a)
        b=select(c,grid_id="b");r=select(c)
        self.assertEqual(len({a,b,r}),3)
        with self.assertRaises(WorkbenchError):c._commit_sculpt(p["sculpt_preview_id"])
        with self.assertRaises(WorkbenchError):prev(c,a)
        with self.assertRaises(WorkbenchError):c.select_sculpt_handoff(**snapshot)
        new=prev(c,r)
        c._clear_sculpt_scope(a)
        self.assertEqual(c._review_sculpt()["sculpt_preview_id"],new["sculpt_preview_id"])

    def test_native_reopen_no_session_or_ticket_resurrection(self):
        with TemporaryDirectory() as tmp:
            c=seed();k=select(c);p=prev(c,k);c._commit_sculpt(p["sculpt_preview_id"])
            expected=c.document.drawing;fn=Path(tmp)/"session.cad.json"
            c.save_project_as(fn,**c.guard());pending=prev(c,select(c,layer="composite"),z=3)
            c.open_project(fn,**c.guard())
            self.assertEqual(c.document.drawing,expected);self.assertIsNone(c.inspect_sculpt_handoff(c.document.id)["scope"])
            with self.assertRaises(WorkbenchError):c._commit_sculpt(pending["sculpt_preview_id"])

    def test_rejects_stale_2d_selection_epoch_without_document_write(self):
        c=seed();c.document.edit(replace(c.document.drawing,entities=(Entity("line",Line((0.,0.),(2.,3.))),)))
        key=select(c);p=prev(c,key);rev=c.document.revision
        c.select_entities(["line"]);c.select_entities([])
        self.assertEqual(c.document.revision,rev)
        self.assertIsNone(c.inspect_sculpt_handoff(c.document.id)["scope"])
        with self.assertRaises(WorkbenchError):c._commit_sculpt(p["sculpt_preview_id"])

    def test_local_polish_donors_and_persistent_mask_intersect_without_widening(self):
        c=seed(policy=Policy(box=(-1.,2.,1.,5.)));old=c.document.drawing
        # Intersection = column x=1: values 4 and 9. Outside neighbours 2,8,6,0
        # must not contribute. Frozen half strength sends both values to 6.5.
        a=select(c,layer="composite");p=c.preview_sculpt_handoff(**c.guard(),scope_id=a,operation="polish",strength=.5)
        self.assertEqual(p["changed_points"],2);self.assertEqual(p["changed_cells_xy"],(1,0,1,1))
        self.assertEqual([s["delta_mm"] for s in p["section_report"]],[0,1.25,2.5,1.25,0])
        c._commit_sculpt(p["sculpt_preview_id"]);new=c.document.drawing
        self.assertEqual([x for x, in F.iter_unpack(new.height_grids[1].elevations)],[2,6.5,8,6,6.5,0])
        self.assertEqual(new.sculpt_layers[0].policy,old.sculpt_layers[0].policy)
        self.assertEqual(new.sculpt_layers[0].solid,old.sculpt_layers[0].solid)
        self.assertEqual(new.sculpt_layers[0].labels,old.sculpt_layers[0].labels)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
        with self.assertRaises(WorkbenchError):
            c.preview_sculpt_handoff(**c.guard(),scope_id=select(c,layer="flow"),operation="polish",strength=.5)

    def test_remote_cross_section_can_miss_a_real_change_not_global_proof(self):
        c=seed();k=select(c,layer="composite",start_xy_mm=[-1,2],end_xy_mm=[3,2])
        # Change top right; report is deliberately on the untouched bottom edge.
        p=prev(c,k,cell=(1,2),z=5)
        self.assertEqual((p["changed_points"],p["sampled_delta_max_mm"]),(1,0))
        self.assertEqual(p["target_height_mm"]-p["old_height_mm"],5)
        self.assertTrue(all(r["before_mm"]==r["after_mm"] for r in p["section_report"]))

    def test_unrelated_failed_selection_preserves_ready_candidate(self):
        c=seed();key=select(c);p=prev(c,key)
        with self.assertRaises(WorkbenchError):select(c,box_xy_mm=[1,3,0,2])
        self.assertEqual(c._review_sculpt()["sculpt_preview_id"],p["sculpt_preview_id"])
        self.assertEqual(c.inspect_sculpt_handoff(c.document.id)["scope"]["scope_id"],key)


class Entrypoints(unittest.TestCase):
    def setUp(self):
        self.app=QApplication.instance() or QApplication([])
        self.ws=Path(self.enterContext(TemporaryDirectory()))
    def test_external_sender_preview_desktop_cancel_then_clocked_repreview(self):
        w=WorkbenchWindow(self.ws);c=seed(w.commands)
        self.addCleanup(self.app.processEvents);self.addCleanup(w.deleteLater)
        async def invoke(tool,params):
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,a:{"ok":True,"result":c.call_local(n,a,ws)}):
                return (await make_server(self.ws).call_tool(tool,params)).structured_content["result"]
        def ask(name,**p):return asyncio.run(invoke(name,p))
        key=ask("select_sculpt_handoff",**args(c))["opened_sculpt_scope_id"];before=c.document.drawing
        for cancel in (True,False):
            p=ask("preview_sculpt_handoff",**c.guard(),scope_id=key,cell=[0,1],target_height_mm=7)
            self.assertTrue(p["desktop_confirmation_required"]);dlg=open_sculpt(w,review=True)
            btn={b.text():b for b in dlg.findChildren(QPushButton)};btn["预览"].click()
            self.assertIn("差值",dlg.findChild(QPlainTextEdit).toPlainText())
            self.assertIs(c.document.drawing,before);btn["取消" if cancel else "确定"].click()
        self.assertEqual(F.unpack_from(c.document.drawing.height_grids[1].elevations,4)[0],11)
        self.assertNotIn("_commit_sculpt",PUBLIC_TOOLS)

    def test_dock_opens_same_scope_editing_layer_invalidates_external_ticket(self):
        w=WorkbenchWindow(self.ws);w.show();self.addCleanup(self.app.processEvents);self.addCleanup(w.deleteLater)
        c=seed(w.commands);key=select(c);p=prev(c,key)
        w.assistant_dock.show_from_menu(True);self.app.processEvents()
        w.assistant_dock.findChild(QPushButton,"a219AssistantSculpt").click()
        dlg=w._operation_form
        self.assertEqual(dlg.findChild(QComboBox,"handoffModel").currentData(),"a")
        self.assertEqual(dlg.findChild(QComboBox,"handoffLayer").currentData(),"flow")
        self.assertEqual(dlg.findChild(QLineEdit,"handoffBox").text(),"1.0,2.0,3.0,5.0")
        layer=dlg.findChild(QComboBox,"handoffLayer");layer.setCurrentIndex(layer.findData("composite"))
        with self.assertRaises(WorkbenchError):c._commit_sculpt(p["sculpt_preview_id"])
        dlg.reject();w.assistant_dock.hide();w.hide()

    def test_offline_form_proposes_and_confirms_same_report_without_provider(self):
        w=WorkbenchWindow(self.ws);c=seed(w.commands);self.addCleanup(self.app.processEvents);self.addCleanup(w.deleteLater)
        select(c,layer="flow");old=c.document.drawing
        dlg=open_handoff(w);dlg.findChild(QLineEdit,"handoffCell").setText("0,1")
        dlg.findChild(QLineEdit,"handoffHeight").setText("5")
        btn={b.text():b for b in dlg.findChildren(QPushButton)};btn["预览"].click()
        self.assertTrue(btn["确定"].isEnabled());self.assertIs(c.document.drawing,old)
        self.assertIn("差值",dlg.findChild(QPlainTextEdit).toPlainText())
        self.assertEqual(c._review_sculpt()["target_height_mm"],5)
        btn["确定"].click();self.assertEqual(F.unpack_from(c.document.drawing.height_grids[1].elevations,4)[0],9)
        c.undo(**c.guard());self.assertEqual(c.document.drawing,old)

    def test_incomplete_ipc_reply_revokes_only_returned_scope(self):
        c=seed();srv=LocalCommandServer(c,self.ws);self.addCleanup(srv.close)
        class Short:
            def readAll(self):return b"{}\n"
            def write(self,b):return len(b)-1
            def disconnectFromServer(self):pass
        def send(fn):
            s=Short();srv.buffers[s]=bytearray()
            with patch.object(srv,"_execute",side_effect=fn):srv._read_once(s)
        def choose(_):return {"ok":True,"result":c.select_sculpt_handoff(**args(c))}
        send(choose);self.assertIsNone(c.inspect_sculpt_handoff(c.document.id)["scope"])
        def race(_):
            out=choose(None);select(c,grid_id="b");return out
        send(race)
        self.assertEqual(c.inspect_sculpt_handoff(c.document.id)["scope"]["grid_id"],"b")
        srv.close();self.assertIsNone(c.inspect_sculpt_handoff(c.document.id)["scope"])
