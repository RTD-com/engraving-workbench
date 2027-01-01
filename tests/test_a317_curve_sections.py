"""Public synthetic import cases, independent of any original drawing."""
import asyncio
from math import pi
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QCheckBox, QPlainTextEdit, QPushButton
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, WorkbenchError
from engraving.geometry import CurveChain, Polyline
from engraving.jdp_bundle_panel import open_bundle
from engraving.mcp_bridge import make_server
from test_s07_jdp_sections import framed, relief_payload


def points(kind, rows):
    return pack("<HH", kind, len(rows)) + b"".join(pack("<ffH", *r) for r in rows)


def composite(*rows, closed=False):
    return pack("<II", int(closed), len(rows)) + b"".join(rows)


class Sections(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.root / "sample.jdp"
        self.c = Commands()

    def write(self, *shapes):
        raw, _ = framed([("Layer", [("group", 17, [(str(i), 1, b) for i,b in enumerate(shapes)]),
                                     ("relief", 256, relief_payload())]), ("Paths", [("p",19,None)])])
        self.source.write_bytes(raw)

    def preview(self, **kwargs):
        return self.c.call_local("preview_jdp_design_bundle",
                                 dict(path=self.source.name, **kwargs, **self.c.guard()), self.root)

    def test_ordered_mixed_sections_exact_handles_and_reverse_arc_survive_reopen(self):
        line = points(1, [(-3,1,0),(-2,1,0),(0,1,0)])
        cubic = points(3, [(0,1,0),(1,5,2),(2,3,0),(3,1,0),(3,0,0),(3,-1,2),(4,-1,0)])
        arc = pack("<H5f",5,3,-1,1,0,-pi/2)
        poly = points(1, [(3,4,0),(6,4,0),(6,8,0),(3,4,0)])
        self.write(composite(line,cubic,arc), composite(poly,closed=True))
        with self.assertRaises(WorkbenchError):
            self.preview()
        p = self.preview(review_curve_sections=True)
        self.assertEqual((p["planar_entities"],p["groups"],p["excluded_stored_paths"]),(2,1,1))
        self.assertEqual(p["section_review"]["source_spans"],8)
        self.assertEqual(p["section_review"]["links"],0)
        self.assertEqual(self.c.document.drawing,Drawing())
        self.c._commit_jdp_bundle(p["jdp_bundle_preview_id"])
        d = self.c.document.drawing
        a,b = [e.geometry for e in d.entities]
        self.assertIsInstance(a,CurveChain)
        self.assertEqual(a.start,(-3,1))
        self.assertEqual(a.steps[2].handles,((1,5),(2,3)))
        self.assertEqual(a.steps[3].handles,((3,0),(3,-1)))
        self.assertLess(a.steps[4].bulge,0)
        self.assertFalse(a.closed)
        self.assertIsInstance(b,Polyline)
        self.assertTrue(b.closed)
        self.assertEqual(len(b.vertices),3)
        self.assertEqual(len(d.height_grids),1)
        self.assertFalse(d.cam_operations)
        self.source.unlink()
        out = self.root / "standalone.cad.json"
        self.c.save_project_as(out,**self.c.guard())
        other = Commands()
        other.open_project(out,**other.guard())
        self.assertEqual(other.document.drawing,d)

    def test_small_closure_gap_retains_both_endpoints_and_explicit_link(self):
        curve = points(3,[(0,0,0),(0,0,0),(.002,0,0),(.004,0,0)])
        self.write(composite(curve,closed=True),composite(curve))
        p = self.preview(review_curve_sections=True)
        self.assertEqual(p["section_review"]["links"],1)
        self.assertAlmostEqual(p["section_review"]["max_gap_mm"],.004)
        self.c._commit_jdp_bundle(p["jdp_bundle_preview_id"])
        a,b = [e.geometry for e in self.c.document.drawing.entities]
        self.assertTrue(a.closed)
        self.assertFalse(b.closed)
        self.assertEqual(a.steps[:-1],b.steps)
        self.assertEqual(a.steps[-1].end,a.start)
        self.assertFalse(a.steps[-1].handles)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing,Drawing())

    def test_unsupported_or_unsafe_sections_fail_the_whole_preview(self):
        valid = points(1,[(1,2,0),(2,3,0),(4,4,0)])
        for bad in (points(3,[(4,4,0),(1,0,0),(2,1,0),(0,0,9)]),
                    points(3,[(4,4,0),(3,3,0),(2,1,0)]),
                    points(1,[(4,4,0),(5,6,7)]), points(1,[(4,4,0),(float("nan"),6,0)]),
                    points(1,[(4,4,0),(4,4,0)]),points(1,[(4.02,4,0),(6,6,0)]),
                    points(1,[(4+i,4,0) for i in range(258)]),pack("<H",9),valid[:-1]):
            self.write(composite(valid),composite(valid,bad))
            with self.assertRaises(WorkbenchError) as err:
                self.preview(review_curve_sections=True)
            self.assertIn("0x",str(err.exception))
            self.assertIsNone(self.c._jdp_bundle)
            self.assertEqual(self.c.document.drawing,Drawing())

    def test_aggregate_span_limit_and_opt_in_type(self):
        line = points(1,[(1,0,0),(2,0,0),(3,1,0)])
        self.write(composite(line),composite(line))
        with self.assertRaises(WorkbenchError):
            self.preview(review_curve_sections=1)
        with patch("engraving.jdp_sections._MAX_PLANAR_SEGMENTS",3):
            with self.assertRaises(WorkbenchError):
                self.preview(review_curve_sections=True)
        self.assertIsNone(self.c._jdp_bundle)
        with patch("engraving.jdp_sections._MAX_PLANAR_SEGMENTS",4):
            p = self.preview(review_curve_sections=True)
        self.assertEqual(p["section_review"]["source_spans"],4)

    def test_sdk_ticket_review_and_manual_cancel(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        self.c=w.commands
        self.write(composite(points(3,[(0,0,0),(1,2,0),(2,2,0),(.005,0,0)]),closed=True))
        async def propose():
            def dispatch(ws,n,a):
                return {"ok":True,"result":self.c.call_local(n,a,ws)}
            with patch("engraving.mcp_bridge.request_tool",side_effect=dispatch):
                r=await make_server(self.root).call_tool("preview_jdp_design_bundle",
                    dict(path=self.source.name,review_curve_sections=True,**self.c.guard()))
                return r.structured_content["result"]
        for review in (False,True):
            if review:
                self.assertEqual(asyncio.run(propose())["section_review"]["links"],1)
            with patch("engraving.jdp_bundle_panel.QFileDialog.getOpenFileName",return_value=(str(self.source),"")):
                dlg=open_bundle(w,review=review)
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            if not review:
                box=dlg.findChild(QCheckBox,"reviewCurveSections")
                self.assertFalse(box.isChecked())
                box.setChecked(True)
            buttons["预览"].click()
            self.assertIn("补接直线 1",dlg.findChild(QPlainTextEdit,"jdpBundleReport").toPlainText())
            self.assertEqual(self.c.document.drawing,Drawing())
            if not review:
                box.setChecked(False)
                self.assertFalse(buttons["确定"].isEnabled())
                self.assertIsNone(self.c._jdp_bundle)
                self.assertFalse(dlg.findChild(QPlainTextEdit,"jdpBundleReport").toPlainText())
            buttons["确定" if review else "取消"].click()
            self.assertIsNone(self.c._jdp_bundle)
        self.assertEqual(len(self.c.document.drawing.entities),1)
