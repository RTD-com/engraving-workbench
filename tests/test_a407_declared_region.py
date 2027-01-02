"""Independent, public synthetic checks for A407; native acceptance runs locally."""
from dataclasses import replace
from fractions import Fraction as F
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.storage import read_project, save_project


class AreaJobs(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.catalog = process_catalog.read_rows([dict(kind="tool",key="flat",version=1,archived=False,
                value=dict(name="Flat sample",group="",unit="mm",fields=dict(shape="flat_end",diameter=2)))])
        pose = dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.fixture = dict(unit="mm",model_to_work=dict(pose,offset=[-10,-20,0]),stock_to_work=pose,
            work_to_device=pose,stock_bounds=[0,0,-8,34,34,0],device_bounds=[0,0,-9,35,35,8],
            clamps_stock=[],material_ref=None)
        rect = Polyline(tuple(Vertex(x,y) for x,y in ((12,22),(42,22),(42,52),(12,52))),closed=True)
        entities = (Entity("outer",Circle((26,36),10)),Entity("island",Circle((26,36),5)),
                    Entity("window",Circle((26,36),2)),Entity("frame",rect),
                    Entity("other",Circle((36,46),2)))
        self.c.document.edit(replace(self.c.document.drawing,entities=entities,process_catalog=self.catalog,
                fixture_setup_json=fixture_setup.encode(self.fixture,self.catalog)))
        self.spec=dict(mode="declared_region",strategy="raster",tool_id="flat..v1",tool_diameter_mm=2,
            stock_bounds_mm=[0,0,34,34],work_origin_mm=[10,20],depth_mm=2.5,max_stepdown_mm=1,safety_z_mm=3,
            boundary_id="outer",island_ids=["island"],window_ids=[],stepover_mm=1.5)

    def args(self, **kw):
        s = dict(self.spec,**kw)
        if s["strategy"]=="edge":
            s.pop("stepover_mm")
        return s

    def propose(self, ids=None, **kw):
        s = self.args(**kw)
        if ids is None:
            ids = [s["boundary_id"],*s["island_ids"],*s["window_ids"]]
        return self.c.preview_process_tree(dict(action="create_planar",entity_ids=ids,parameters=s),**self.c.guard())

    def preview(self, **kw):
        s = self.args(**kw)
        return self.c.cam_preview([s["boundary_id"],*s["island_ids"],*s["window_ids"]],s,**self.c.guard())

    def test_rectangular_multi_island_nested_lines_are_clipped_not_just_labelled(self):
        p = self.preview(boundary_id="frame",island_ids=["island","other"],window_ids=["window"])
        review = p["region_job_review"]
        self.assertEqual(review["levels_work_z_mm"],[-1,-2,-2.5])
        self.assertEqual(review["regions"][1]["parent_island_id"],"island")
        self.assertFalse(review["coverage_verified"]); self.assertTrue(review["residual_material_possible"])
        self.assertEqual({tuple(v["point_work_mm"]) for v in review["unreachable_witnesses"]},
                         {(2,2),(32,2),(32,32),(2,32)})
        paths=p["levels"][0]["paths"]
        self.assertEqual({r["region_id"] for r in paths},{"frame","window"})
        for row in paths:
            a,b = [row["centerline"][k] for k in ("start","end")]
            self.assertEqual(a[1],b[1]); y=a[1]
            if row["region_id"]=="window":
                self.assertLessEqual(max(hypot(x-16,y-16) for x in (a[0],b[0])),1)
                continue
            for cx,cy,r in ((16,16,5),(26,26,2)):
                x = min(max(cx,min(a[0],b[0])),max(a[0],b[0]))
                self.assertGreaterEqual(hypot(x-cx,y-cy),r+1)

    def test_concentric_rings_are_native_and_radial_order_is_explicit(self):
        for direction,expected in [("inward",[9,7.5,6]),("outward",[6,7.5,9])]:
            p=self.preview(strategy="rings",radial_order=direction)
            shapes=p["region_job_review"]["centerlines_work"]
            self.assertEqual([s["type"] for s in shapes],["CIRCLE"]*3)
            self.assertEqual([s["radius"] for s in shapes],expected)
            self.assertTrue(all(tuple(s["center"])==(16,16) for s in shapes))

    def test_spiral_is_one_continuous_curve_and_every_chord_clears_island(self):
        def vertices(order):
            s=self.preview(strategy="spiral",radial_order=order,chord_tolerance_mm=.05)
            p=s["levels"][0]["paths"]
            self.assertEqual(len(p),1)
            self.assertFalse(p[0]["closed"]);self.assertEqual(p[0]["role"],"spiral")
            return p[0]["centerline"]["vertices"]
        v=vertices("outward"); self.assertGreater(len(v),16)
        self.assertEqual(v,list(reversed(vertices("inward"))))
        for a,b in zip(v,v[1:]):
            ax,ay=F(a[0])-16,F(a[1])-16;bx,by=F(b[0])-16,F(b[1])-16
            dx,dy=bx-ax,by-ay
            u=max(0,min(1,-(ax*dx+ay*dy)/(dx*dx+dy*dy)))
            self.assertGreaterEqual((ax+u*dx)**2+(ay+u*dy)**2,36)
            self.assertLessEqual(max(ax*ax+ay*ay,bx*bx+by*by),81)

    def test_finish_is_not_evidence_of_bulk_removal(self):
        r=self.preview(strategy="edge",edge_passes=3,edge_allowance_mm=.5)["region_job_review"]
        self.assertEqual([g["radius"] for g in r["centerlines_work"]],[8.5,6.5,8.75,6.25,9,6])
        self.assertEqual(r["regions"][0]["residual_review"],"boundary_only")
        self.assertFalse(r["stock_removal_simulated"]);self.assertFalse(r["machine_output_allowed"])
        self.assertIsNone(r["feed_mm_min"])

    def test_wrong_roles_touches_missing_selection_and_unsupported_shape_reject(self):
        for kw in (dict(boundary_id="island",island_ids=["outer"]),
                   dict(ids=["outer","island"],window_ids=["window"]),
                   dict(window_ids=["other"]), dict(island_ids=["window","island"]),
                   dict(boundary_id="frame",strategy="spiral",radial_order="inward",chord_tolerance_mm=.05)):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):self.propose(**kw)
        d=self.c.document.drawing
        self.c.document.edit(replace(d,entities=d.entities+(Entity("touch",Circle((31,36),5)),)))
        with self.assertRaises(WorkbenchError):self.propose(island_ids=["touch"])
        self.assertFalse(self.c.document.drawing.cam_operations)

    def test_inaccessible_band_or_window_cannot_be_omitted(self):
        d=self.c.document.drawing
        self.c.document.edit(replace(d,entities=d.entities+(Entity("tight",Circle((26,36),8.5)),
                                                           Entity("tiny",Circle((26,36),.6)))))
        for kw in (dict(strategy="rings",radial_order="inward",island_ids=["tight"]),dict(window_ids=["tiny"])):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError) as caught:self.propose(**kw)
            self.assertTrue(any(key in str(caught.exception) for key in ("tight","tiny")))
        self.assertFalse(self.c.document.drawing.cam_operations)

    def test_parameter_budget_fixture_and_project_guards(self):
        for kw in (dict(stepover_mm=3), dict(strategy="edge",edge_passes=1,edge_allowance_mm=.2),
                   dict(strategy="spiral",radial_order="inward",chord_tolerance_mm=1e-6),
                   dict(tool_id="flat..v9"),dict(depth_mm=8),dict(work_origin_mm=[0,0])):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):self.propose(**kw)
        # Clamp at island centre is not under a ring cut. We do not certify its
        # clearance by looking only at the ring endpoints or forgetting transfer.
        self.fixture.update(clamps_stock=[[15,15,-1,17,17,3]])
        d=self.c.document.drawing
        self.c.document.edit(replace(d,fixture_setup_json=fixture_setup.encode(self.fixture,self.catalog)))
        with self.assertRaises(WorkbenchError):self.propose(strategy="rings",radial_order="inward")

    def test_request_storage_refresh_and_one_step_undo(self):
        kw=dict(strategy="rings",radial_order="outward")
        cert=self.propose(**kw)
        with self.assertRaises(WorkbenchError):
            self.c.cam_commit(["outer","island"],self.args(**kw),plan_hash=cert["calculation_hash"],
                              request_id="no-direct",**self.c.guard())
        oid=self.c._commit_tree(cert["tree_preview_id"])["operation_id"]
        with TemporaryDirectory() as t:
            path=Path(t)/"area.json";save_project(self.c.document.drawing,path)
            other=Commands();other.document.edit(read_project(path))
            self.assertEqual(other.cam_get(other.document.id,oid)["preview"]["region_job_review"],cert["region_job_review"])
        self.c.move_entities(["window"],(1,0),**self.c.guard())
        self.assertFalse(self.c.cam_get(self.c.document.id,oid)["stale"])
        self.c.move_entities(["island"],(1,0),**self.c.guard())
        self.assertIsNone(self.c.cam_get(self.c.document.id,oid)["preview"])
        with self.assertRaises(WorkbenchError):
            self.c.preview_process_tree(dict(action="refresh",operation_id=oid),**self.c.guard())
        self.c.undo(**self.c.guard())
        self.assertFalse(self.c.cam_get(self.c.document.id,oid)["stale"])

    def test_mouse_selects_each_role_and_retires_previous_ticket(self):
        from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.declared_region_panel import open_region_job
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as t:
            w=WorkbenchWindow(Path(t))
            try:
                w.commands.document.edit(self.c.document.drawing);w.commands.select_entities(["outer","island"]);w.show()
                dlg=open_region_job(w);app.processEvents()
                for name,val in (("role_outer","boundary"),("role_island","island"),("tool","flat..v1"),
                                 ("strategy","rings"),("order","outward")):
                    box=dlg.findChild(QComboBox,"region_job_"+name);box.setCurrentIndex(box.findData(val))
                for k in ("depth_mm","max_stepdown_mm","safety_z_mm","stepover_mm"):
                    dlg.findChild(QLineEdit,"region_job_"+k).setText(str(self.spec[k]))
                dlg.findChild(QPushButton,"commandPreview").click()
                ticket=w.commands._tree_ticket[3]
                self.assertEqual(w.commands._review_tree(ticket)["region_job_review"],
                                 self.propose(strategy="rings",radial_order="outward")["region_job_review"])
                dlg.findChild(QLineEdit,"region_job_depth_mm").setText("3")
                self.assertIsNone(w.commands._tree_ticket)
            finally:
                w.hide();w.deleteLater();app.processEvents()
