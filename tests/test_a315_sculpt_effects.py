"""A315 synthetic-only checks. No original-program or machine evidence."""
import asyncio
from dataclasses import replace
from math import inf,nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QPushButton
from engraving.commands import Commands,PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.height_grid import SOURCE_Z,HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.sculpt_brush_panel import StrokePad,screen
from engraving.sculpt_effect_panel import open_effect,open_section
from engraving.sculpt_layer_panel import open_sculpt
from engraving.sculpt_layers import F,Policy,initialize


def seed(c=None,*,values=None,colors=None,policy=Policy()):
    c=c or Commands()
    z=list(values) if values is not None else [0,1,2,2,3,4,4,5,6]
    src=HeightGrid("source","synthetic",3,3,(10.,-4.),(2.,3.),b"".join(F.pack(v) for v in z),
                   z_basis=SOURCE_Z,z_datum_mm=None)
    r,g=initialize(src,"derived")
    if colors is not None:
        labels=b"".join(bytes(4) if v is None else bytes((1,v,0,0)) for v in colors)
        r=replace(r,labels=labels)
    r=replace(r,policy=policy)
    c.document.edit(replace(c.document.drawing,height_grids=(src,g),sculpt_layers=(r,)))
    return c


def preview(c,m,**kw):
    return c.preview_sculpt_effect(m,"derived",**c.guard(),**kw)


def inspect(c,a,b,layer="composite",samples=3):
    return c.inspect_sculpt_section(c.document.id,"derived",a,b,layer,samples)


class SampleMath(unittest.TestCase):
    def test_arbitrary_clipped_reversed_endpoints_distance_and_nonplanar_midpoint(self):
        # On [10,12] x [-4,-1] only upper-right has 8; along diagonal
        # z(t)=8*t*t. Linear endpoint interpolation would incorrectly return 4 rather than 2.
        c=seed(values=[0,0,0,0,8,0,0,0,0]);old=c.document.drawing;guard=c.guard()
        for a,b,z,xy in (([8,-7],[12,-1],[0,2,8],[(10,-4),(11,-2.5),(12,-1)]),
                         ([12,-1],[8,-7],[8,2,0],[(12,-1),(11,-2.5),(10,-4)])):
            p=inspect(c,a,b);rows=p["samples"]
            self.assertTrue(p["clipped"]);self.assertIsNone(p["z_datum_mm"])
            self.assertEqual([(r["x_mm"],r["y_mm"]) for r in rows],xy)
            self.assertEqual([r["height_mm"] for r in rows],z)
            self.assertAlmostEqual(rows[-1]["distance_from_clipped_start_mm"],13**.5)
        self.assertEqual([p["height_mm"] for p in inspect(c,[14,-4],[14,2],"flow")["samples"]],[0,0,0])
        for a,b,count in (([0,0],[1,1],3),([8,-1],[10,-4],3),([10,-4],[10,-4],3),
                           ([10,-4],[12,-1],257),([10,-4],[12,-1],True)):
            with self.assertRaises(WorkbenchError):inspect(c,a,b,samples=count)
        self.assertEqual(c.guard(),guard);self.assertIs(c.document.drawing,old)

    def test_decimal_last_column_and_one_ulp_outside_never_clamped(self):
        c=Commands();src=HeightGrid("s","decimal grid",3,3,(-.2,.1),(.3,.2),
                                    b"".join(F.pack(i) for i in range(9)),z_basis=SOURCE_Z,z_datum_mm=None)
        r,g=initialize(src,"derived")
        c.document.edit(replace(c.document.drawing,height_grids=(src,g),sculpt_layers=(r,)))
        x,y=g.last_xy_mm
        report=inspect(c,[x,.1],[x,y])
        self.assertEqual([report["samples"][k]["height_mm"] for k in (0,-1)],[2.,8.])
        self.assertFalse(report["clipped"])
        with self.assertRaises(WorkbenchError):inspect(c,[nextafter(x,inf),.1],[nextafter(x,inf),y])
        left=nextafter(x,-inf)
        self.assertEqual(inspect(c,[left,y],[left,.1])["samples"][0]["x_mm"],left)

    def test_seed_does_not_jump_diagonals_unknowns_or_masks(self):
        c=seed(colors=[1,1,0,0,0,1,1,None,1])
        old=c.document.drawing;p=preview(c,"seed_color",cell=[0,0],swatch=[0,4,0]);self.assertEqual(p["changed_points"],2)
        c._commit_sculpt(p["sculpt_preview_id"]);after=c.document.drawing
        self.assertEqual(after.height_grids,old.height_grids)
        before,r=old.sculpt_layers[0],after.sculpt_layers[0]
        self.assertEqual((r.solid,r.flow),(before.solid,before.flow))
        self.assertEqual(r.labels[:8],bytes((1,0,4,0))*2);self.assertEqual(r.labels[8:],before.labels[8:])
        with self.assertRaises(WorkbenchError):preview(c,"seed_color",cell=[2,1],swatch=[9,9,9])
        mask=seed(colors=[1]*9,policy=Policy((10,-4,10,2)))
        p=preview(mask,"seed_color",cell=[0,0],swatch=[2,0,0]);self.assertEqual(p["changed_points"],3)

    def test_height_fill_is_inclusive_preserves_unknown_datum_does_not_write_z(self):
        for side,n in (("at_least",5),("at_most",5)):
            c=seed();before=c.document.drawing
            p=preview(c,"level_color",cell=[1,1],swatch=[0,0,0],side=side)
            self.assertEqual(p["parameters"]["threshold_mm"],3)
            self.assertEqual(p["changed_points"],n)
            c._commit_sculpt(p["sculpt_preview_id"])
            props=c.inspect_sculpt_properties(c.document.id,"derived")
            self.assertEqual((props["known_swatch_count"],props["unknown_swatch_count"],props["vertices"]),(n,9-n,9))
            self.assertEqual(props["span_xy_mm"],(4,6));self.assertIsNone(props["z_datum_mm"])
            self.assertIs(c.document.drawing.height_grids[1],before.height_grids[1])

    def test_polish_frozen_source_and_protected_donors(self):
        c=seed(values=[0,0,0,0,12,0,0,0,0])
        old=c.document.drawing;p=preview(c,"polish",strength=.5);self.assertEqual(p["changed_points"],5)
        c._commit_sculpt(p["sculpt_preview_id"]);new=c.document.drawing
        self.assertEqual([v for v, in F.iter_unpack(new.height_grids[1].elevations)],[0,2,0,2,6,2,0,2,0])
        self.assertEqual(new.sculpt_layers[0].labels,old.sculpt_layers[0].labels)
        self.assertEqual(new.sculpt_layers[0].solid,old.sculpt_layers[0].solid)
        self.assertEqual(new.height_grids[0],old.height_grids[0])
        restricted=seed(values=[12,0,24,0,0,0,0,0,0],policy=Policy((12,-4,12,2)))
        with self.assertRaises(WorkbenchError):preview(restricted,"polish",strength=.5)


class Workflow(unittest.TestCase):
    def setUp(self):self.root=Path(self.enterContext(TemporaryDirectory()))

    def test_native_reopen_and_colour_only_edit_undo(self):
        c=seed();old=c.document.drawing
        p=preview(c,"level_color",cell=[0,1],swatch=[3,0,9],side="at_most");c._commit_sculpt(p["sculpt_preview_id"])
        changed=c.document.drawing;c.undo(**c.guard());self.assertEqual(c.document.drawing,old)
        c.redo(**c.guard());saved_section=inspect(c,[11,-3.5],[14,2]);path=self.root/"sample.cad.json"
        c.save_project_as(path,**c.guard());c.open_project(path,**c.guard());self.assertEqual(c.document.drawing,changed)
        self.assertEqual(inspect(c,[11,-3.5],[14,2]),saved_section)
        self.assertNotIn("_commit_sculpt",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):
            c.document.edit(replace(changed,sculpt_layers=(replace(changed.sculpt_layers[0],grid_id="missing"),)))

    def test_short_write_race_close_and_read_preserves_other_preview(self):
        app=QApplication.instance() or QApplication([]);c=seed();server=LocalCommandServer(c,self.root)
        self.addCleanup(app.processEvents);self.addCleanup(server.close)
        def go():return preview(c,"level_color",cell=[0,0],swatch=[1,2,3],side="at_least")
        class Short:
            def readAll(self):return b"{}\n"
            def write(self,b):return len(b)-1
            def disconnectFromServer(self):pass
        def send(fn):
            s=Short();server.buffers[s]=bytearray()
            with patch.object(server,"_execute",side_effect=fn):server._read_once(s)
        send(lambda _:{"ok":True,"result":go()});self.assertIsNone(c._sculpt_ticket)
        def race(_):
            first=go();go();return {"ok":True,"result":first}
        send(race);second=c._review_sculpt()["sculpt_preview_id"]
        inspect(c,[10,-4],[14,2]);self.assertEqual(c._review_sculpt()["sculpt_preview_id"],second)
        server.close();self.assertIsNone(c._sculpt_ticket)

    def test_sdk_preview_desktop_confirm_and_cancel(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=seed(w.commands);old=c.document.drawing
        async def ask():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,a:{"ok":True,"result":c.call_local(n,a,ws)}):
                return (await make_server(self.root).call_tool("preview_sculpt_effect",dict(mode="level_color",
                        grid_id="derived",cell=[1,1],swatch=[0,2,0],side="at_least",**c.guard()))).structured_content["result"]
        for cancel in (True,False):
            self.assertTrue(asyncio.run(ask())["desktop_confirmation_required"])
            dialog=open_sculpt(w,review=True);btn={x.text():x for x in dialog.findChildren(QPushButton)}
            btn["预览"].click();self.assertIs(c.document.drawing,old);btn["取消" if cancel else "确定"].click()
            if cancel:self.assertIsNone(c._sculpt_ticket)
        self.assertEqual(c.inspect_sculpt_properties(c.document.id,"derived")["known_swatch_count"],5)

    def test_section_mouse_colour_pick_and_stale_readonly_window(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        c=seed(w.commands);old=c.document.drawing
        dlg=open_section(w);pad=dlg.pad
        guard=c.guard();dlg.display.setCurrentIndex(dlg.display.findData("swatch"));self.assertEqual(c.guard(),guard)
        QTest.mousePress(pad,Qt.MouseButton.LeftButton,pos=screen(pad.g,10,-4).toPoint())
        QTest.mouseRelease(pad,Qt.MouseButton.LeftButton,pos=screen(pad.g,14,2).toPoint())
        # Pixel picks need not be exact engineering coordinates.
        self.assertTrue(dlg.start.text());self.assertTrue(dlg.end.text())
        dlg.read_section();self.assertIn("33 点",dlg.result.text());self.assertIs(c.document.drawing,old)
        edit=open_effect(w);combo=edit.findChild(QComboBox,"effectMode");combo.setCurrentIndex(combo.findData("level_color"))
        pad=edit.findChild(StrokePad);QTest.mouseClick(pad,Qt.MouseButton.LeftButton,pos=screen(pad.g,12,-1).toPoint())
        self.assertEqual(edit.findChild(QLineEdit,"effectSeed").text(),"1,1")
        edit.reject()
        p=preview(c,"level_color",cell=[0,0],swatch=[1,0,0],side="at_least");c._commit_sculpt(p["sculpt_preview_id"])
        dlg.read_section();self.assertIn("工程已变化",dlg.prop.text());dlg.close();app.processEvents()
