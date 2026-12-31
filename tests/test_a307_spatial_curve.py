"""Synthetic design-space tests only. Run locally; no private fixture required."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication,QEvent
from PySide6.QtWidgets import QApplication,QComboBox,QLabel,QLineEdit,QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, Drawing, WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.spatial_curve import CurveLink
from engraving.spatial_curve_panel import open_curve_history
from engraving.spatial_design import Origin, SpatialObject

FACE=((0,0,0),(4,0,4),(4,3,4),(0,3,0))  # z=x; oriented outward normal (-1,0,1)
LINE=((-2,1,10),(6,1,10))


def project(line=LINE,vector=(0,0,-1),face=FACE):
    return CurveLink("out","project_ray","surface",None,face,vector,"input",line)


class Analytic(unittest.TestCase):
    def test_finite_forward_projection_is_clipped_in_source_order(self):
        self.assertEqual(project().vertices,((0,1,0),(4,1,4)))
        self.assertEqual(project(LINE[::-1]).vertices,((4,1,4),(0,1,0)))
        self.assertEqual(project(vector=(0,0,-6)).vertices,project().vertices)
        # Source starts on the forbidden side of the mother; only t_ray>=0 remains.
        self.assertEqual(project(((0,1,-1),(4,1,7))).vertices,((1,1,1),(4,1,4)))
        self.assertEqual(project(((-2,0,10),(6,0,10))).vertices,((0,0,0),(4,0,4)))

    def test_section_direction_uses_ordered_surface_winding_and_cut_normal(self):
        def cut(face,normal,origin=(0,2,0)):
            return CurveLink("out","plane_section","surface",None,face,normal,section_origin_mm=origin)
        forward=((4,2,4),(0,2,0))
        self.assertEqual(cut(FACE,(0,1,0)).vertices,forward)
        self.assertEqual(cut(FACE,(0,-2,0)).vertices,forward[::-1])
        self.assertEqual(cut(FACE[::-1],(0,1,0)).vertices,forward[::-1])
        self.assertEqual(cut(FACE,(0,1,0),(0,0,0)).vertices,((4,0,4),(0,0,0)))

    def test_no_fake_line_for_parallel_away_disjoint_tangent_coplanar_or_nonplanar(self):
        for fun in (lambda: project(vector=(1,0,1)),lambda: project(vector=(0,0,1)),
                    lambda: project(((-2,12,10),(6,12,10))),lambda: project(((0,1,10),(0,1,12))),
                    lambda: project(face=FACE[:3]+((0,3,.01),)),
                    lambda: CurveLink("out","plane_section","surface",None,FACE,(-1,0,1),section_origin_mm=(0,0,0)),
                    lambda: CurveLink("out","plane_section","surface",None,FACE,(1,1,0),section_origin_mm=(0,0,0))):
            with self.subTest(fun=fun),self.assertRaises(ValueError):
                fun()

    def test_explicit_triangle_and_far_origin_thin_section(self):
        f=((0,0,0),(4,0,4),(0,4,0))
        link=CurveLink("out","project_ray","mesh",2,f,(0,0,-1),"input",LINE)
        self.assertEqual(link.vertices,((0,1,0),(3,1,3)))
        o=2**40
        tri=((o,0,0),(o+1/512,0,0),(o,2,0))
        small=CurveLink("out","plane_section","mesh",0,tri,(0,1,0),section_origin_mm=(0,1,0))
        self.assertEqual(small.vertices,((o+1/1024,1,0),(o,1,0)))


class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.surface=SpatialObject("surface","bilinear_patch",Origin("authored"),FACE)
        self.line=SpatialObject("input","line",Origin("authored"),LINE)
        self.old=Drawing(spatial_objects=(self.surface,self.line))
        self.c=Commands()
        self.c.document=Document(self.old)
        self.args=dict(mode="project_ray",surface_id="surface",line_id="input",vector=[0,0,-1])

    def preview(self):
        return self.c.call_local("preview_spatial_curve",self.args|self.c.guard(),self.root)

    def test_newer_ticket_survives_old_drop_undo_redo_save_and_tamper(self):
        c=self.c
        a,b=self.preview(),self.preview()
        self.assertIs(c.document.drawing,self.old)
        c._drop_spatial_curve(a["spatial_curve_preview_id"])
        with self.assertRaises(WorkbenchError): c._commit_spatial_curve(a["spatial_curve_preview_id"])
        self.assertNotIn("_commit_spatial_curve",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):
            c.call_local("_commit_spatial_curve",{"key":b["spatial_curve_preview_id"]},self.root)
        c._commit_spatial_curve(b["spatial_curve_preview_id"])
        result=c.document.drawing
        self.assertEqual(result.spatial_objects[:2],self.old.spatial_objects)
        self.assertFalse(result.cam_operations)
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing,self.old)
        c.redo(**c.guard())
        path=self.root/"section.cad.json"
        c.save_project_as(path,**c.guard())
        raw=json.loads(path.read_text("utf-8"))
        self.assertEqual((raw["schema_version"],raw["spatial_curve_base_schema_version"]),(36,32))
        c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing,result)
        raw["spatial_curve_history"][0]["vector"]=[0,0,1]
        path.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())

    def test_declared_face_and_unresolved_direct_parents_remain_traceable(self):
        c=self.c
        mesh=SpatialObject("mesh","triangle_mesh",Origin("authored"),FACE,((0,1,2),(0,2,3)))
        c.document=Document(replace(self.old,spatial_objects=(mesh,self.line)))
        args=self.args|dict(surface_id="mesh")
        for idx in (None,False,2,-1):
            with self.subTest(idx=idx),self.assertRaises(WorkbenchError):
                c.preview_spatial_curve(**args,face_index=idx,**c.guard())
        report=c.preview_spatial_curve(**args,face_index=0,**c.guard())
        c._commit_spatial_curve(report["spatial_curve_preview_id"])
        d=c.document.drawing
        out=d.spatial_objects[-1]
        self.assertEqual(out.vertices[1],(4,1,4))
        # Keep this result while changing only its direct source line and removing its mother.
        replaced=replace(self.line,vertices=LINE[::-1])
        c.document.edit(replace(d,spatial_objects=(replaced,out)))
        path=self.root/"detached.cad.json"
        c.save_project_as(path,**c.guard())
        c.open_project(path,**c.guard())
        info=c.inspect_spatial_curve(out.id,c.document.id)
        self.assertEqual(info["direct_dependencies"],{"mesh":"missing","input":"changed"})
        self.assertEqual(info["recipe"]["line_xyz_mm"],LINE)
        self.assertEqual(info["start_mm"],out.vertices[0])

    def test_metadata_only_edit_rejects_bad_links_without_changing_history(self):
        c=self.c
        c._commit_spatial_curve(self.preview()["spatial_curve_preview_id"])
        doc=c.document
        before=doc.drawing
        rev=doc.revision
        history=doc.history_status
        link=before.spatial_curve_links[0]
        for invalid in ((link,link),[link],(replace(link,result_id="missing"),),
                        (replace(link,line_xyz_mm=LINE[::-1]),)):
            with self.subTest(links=invalid):
                edit=replace(before,spatial_curve_links=invalid)
                self.assertIs(edit.spatial_objects,before.spatial_objects)
                with self.assertRaisesRegex(WorkbenchError,"空间曲线"):
                    doc.edit(edit)
                self.assertIs(doc.drawing,before)
                self.assertEqual(doc.revision,rev)
                self.assertEqual(doc.history_status,history)

    def test_history_panel_close_and_delete_disconnect_only_its_receiver(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        self.c._commit_spatial_curve(self.preview()["spatial_curve_preview_id"])
        w.commands.document=Document(self.c.document.drawing)
        with patch.object(w.commands,"inspect_spatial_curve",wraps=w.commands.inspect_spatial_curve) as inspect:
            a,b=open_curve_history(w),open_curve_history(w)
            self.assertEqual(inspect.call_count,2)
            a.reject()
            # Before deferred destruction, finished must have disconnected a.
            w._document_refreshed.emit()
            self.assertEqual(inspect.call_count,3)
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            w._document_refreshed.emit()
            self.assertEqual(inspect.call_count,4)
            b.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            w._document_refreshed.emit()
            self.assertEqual(inspect.call_count,4)

    def test_legacy_wrapper_does_not_admit_history_and_saved_result_is_checked(self):
        c=self.c
        path=self.root/"old.cad.json"
        c.save_project_as(path,**c.guard())
        old=json.loads(path.read_text("utf-8"))
        self.assertEqual(old["schema_version"],32)
        c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing.spatial_curve_links,())
        c._commit_spatial_curve(self.preview()["spatial_curve_preview_id"])
        other=self.root/"new.cad.json"
        c.save_project_as(other,**c.guard())
        new=json.loads(other.read_text("utf-8"))
        raw=new["spatial_curve_history"]
        old["spatial_curve_history"]=raw
        path.write_text(json.dumps(old),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())
        new["spatial_objects"][-1]["xyz_mm"][1][1]+=1
        other.write_text(json.dumps(new),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(other,**c.guard())

    def test_stale_document_and_rejected_preview_have_no_commit(self):
        k=self.preview()["spatial_curve_preview_id"]
        self.c.document=Document(self.old)
        with self.assertRaises(WorkbenchError): self.c._commit_spatial_curve(k)
        before=self.preview()["spatial_curve_preview_id"]
        with self.assertRaises(WorkbenchError):
            self.c.preview_spatial_curve(**(self.args|dict(vector=(0,0,1))),**self.c.guard())
        with self.assertRaises(WorkbenchError): self.c._commit_spatial_curve(before)
        self.assertIs(self.c.document.drawing,self.old)

    def test_desktop_mouse_fields_and_ai_review_the_same_frozen_candidate(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        w.commands.document=Document(self.old)
        next(a for a in w.actions() if a.text()=="空间投影与截面线…").trigger()
        dialog=w._operation_form
        for key in ("input","surface"):
            combo=next(x for x in dialog.findChildren(QComboBox) if x.findData(key)>=0)
            combo.setCurrentIndex(combo.findData(key))
        vector=next(x for x in dialog.findChildren(QLineEdit) if "零向量" in x.placeholderText())
        vector.setText("0,0,-1")
        buttons={b.text():b for b in dialog.findChildren(QPushButton)}
        buttons["预览"].click()
        self.assertTrue(buttons["确定"].isEnabled())
        vector.setText("0,0,-2")
        self.assertFalse(buttons["确定"].isEnabled())
        buttons["取消"].click()
        self.assertIs(w.commands.document.drawing,self.old)
        async def propose():
            srv=make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":w.commands.call_local(n,data,ws)}):
                return (await srv.call_tool("preview_spatial_curve",self.args|w.commands.guard())).structured_content["result"]
        report=asyncio.run(propose())
        next(a for a in w.actions() if a.text()=="复核空间曲线候选…").trigger()
        dialog=w._operation_form
        buttons={b.text():b for b in dialog.findChildren(QPushButton)}
        self.assertFalse(buttons["确定"].isEnabled())
        buttons["预览"].click()
        self.assertTrue(any("起点" in l.text() and "母面 surface" in l.text() for l in dialog.findChildren(QLabel)))
        buttons["确定"].click()
        self.assertEqual(w.commands.document.drawing.spatial_objects[-1].id,report["recipe"]["result_id"])
