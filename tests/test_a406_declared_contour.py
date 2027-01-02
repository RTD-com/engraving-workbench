"""A406 public synthetic exercises. Local native/physical acceptance is separate."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, Vertex, geometry_from_dict
from engraving.segments import segments_of
from engraving.storage import read_project, save_project


class ContourJobs(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.catalog = process_catalog.read_rows([dict(kind="tool",key="mill",version=1,archived=False,
                value=dict(name="Synthetic flat",group="",unit="mm",fields=dict(shape="flat_end",diameter=2)))])
        pose = dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.frame = dict(unit="mm",model_to_work=dict(pose, offset=[-10,-20,0]),stock_to_work=pose,
            work_to_device=pose,stock_bounds=[0,0,-6,30,30,0],device_bounds=[-1,-1,-10,31,31,8],
            clamps_stock=[],material_ref=None)
        sources = (Entity("l",Line((15,25),(25,25))),Entity("a",Arc((20,30),4,0,180)),
                   Entity("c",Circle((20,30),4)))
        d = self.c.document.drawing
        self.c.document.edit(replace(d,entities=sources,process_catalog=self.catalog,
            fixture_setup_json=fixture_setup.encode(self.frame,self.catalog)))
        self.spec = dict(mode="declared_contour",intent="trace",tool_id="mill..v1",tool_diameter_mm=2,
            depth_mm=2.5,max_stepdown_mm=1,safety_z_mm=3,work_origin_mm=[10,20],stock_bounds_mm=[0,0,30,30],
            compensation="left",direction="from_start")

    def proposal(self, key="l", **changes):
        return self.c.preview_process_tree(dict(action="create_planar",entity_ids=[key],
                            parameters=dict(self.spec,**changes)),**self.c.guard())

    def param_closed(self, **changes):
        return dict(dict(intent="profile",direction="clockwise",compensation="outside",start_near_mm=[0,10]),**changes)

    def shape(self, result):
        wire = result["contour_job_review"]["centerline_work"]
        return geometry_from_dict(wire["type"],wire)

    def change_fixture(self, **kw):
        self.frame.update(kw)
        d = self.c.document.drawing
        self.c.document.edit(replace(d,fixture_setup_json=fixture_setup.encode(self.frame,self.catalog)))

    def test_open_left_is_relative_to_chosen_start(self):
        for direction,side,first,last in [
            ("from_start","left",[5,6],[15,6]),("from_end","left",[15,4],[5,4]),
            ("from_end","right",[15,6],[5,6]),("from_start","none",[5,5],[15,5])]:
            with self.subTest(direction=direction,side=side):
                review = self.proposal(direction=direction,compensation=side)["contour_job_review"]
                self.assertEqual((review["start_work_mm"],review["end_work_mm"]),(first,last))
                self.assertEqual(review["levels_work_z_mm"],[-1,-2,-2.5])
                self.assertFalse(review["machine_output_allowed"]);self.assertIsNone(review["feed_mm_min"])

    def test_open_analytic_arcs_keep_signed_sweep_on_reversal_and_offset(self):
        for direction,side,r,sweep in [("from_start","left",3,180),("from_end","left",5,-180),
                                       ("from_end","right",3,-180),("from_end","none",4,-180)]:
            with self.subTest(direction=direction,side=side):
                (edge,) = segments_of(self.shape(self.proposal("a",direction=direction,compensation=side)))
                self.assertAlmostEqual(edge.arc.sweep,sweep);self.assertAlmostEqual(edge.arc.radius,r)
                self.assertAlmostEqual(edge.arc.center[0],10);self.assertAlmostEqual(edge.arc.center[1],10)
                self.assertAlmostEqual(edge.start[0],10+(r if direction=="from_start" else -r))

    def test_closed_offset_is_independent_of_direction_and_node_anchor(self):
        for direction,sign in [("clockwise",-1),("counterclockwise",1)]:
            for side,r in [("inside",3),("outside",5),("none",4)]:
                with self.subTest(direction=direction,side=side):
                    result = self.proposal("c",**self.param_closed(direction=direction,compensation=side))
                    first,last = segments_of(self.shape(result))
                    self.assertAlmostEqual(first.arc.sweep,sign*180);self.assertAlmostEqual(last.arc.sweep,sign*180)
                    self.assertAlmostEqual(first.arc.radius,r)
                    self.assertEqual(result["contour_job_review"]["start_work_mm"],[10-r,10])

    def test_depth_type_geometry_and_explicit_field_contract(self):
        self.assertEqual(self.proposal("c",**self.param_closed(intent="through_cut",depth_mm=6))["contour_job_review"]["levels_work_z_mm"][-1],-6)
        for key,changes in [("l",dict(depth_mm=6)),("l",self.param_closed()),("c",{}),
                            ("l",dict(direction="clockwise")),("l",dict(compensation="inside")),
                            ("l",dict(tool_id="mill..v2")),("l",dict(tool_diameter_mm=4)),
                            ("l",dict(start_near_mm=[0,0])),("c",self.param_closed(intent="through_cut",depth_mm=3)),
                            ("c",self.param_closed(start_near_mm=None))]:
            with self.subTest(key=key,changes=changes), self.assertRaises(WorkbenchError):self.proposal(key,**changes)
        with self.assertRaises(WorkbenchError):
            self.c.cam_preview(["a","l"],self.spec,**self.c.guard())
        self.assertFalse(self.c.document.drawing.cam_operations)

    def test_mixed_line_arc_reversed_and_intersection_guards(self):
        d = self.c.document.drawing
        mixed = Polyline((Vertex(14,25),Vertex(20,25,1),Vertex(24,25)))
        crossed = (Vertex(12,22),Vertex(22,32),Vertex(12,32),Vertex(22,22))
        self.c.document.edit(replace(d, entities=d.entities+(Entity("m",mixed),Entity("x",Polyline(crossed)),
                Entity("r",Polyline(crossed,closed=True)),)))
        rev = segments_of(self.shape(self.proposal("m",direction="from_end",compensation="none")))
        self.assertEqual(len(rev),2);self.assertLess(rev[0].arc.sweep,0); self.assertIsNone(rev[1].arc)
        self.assertEqual(self.proposal("x",compensation="none")["contour_job_review"]["segment_count"],3)
        for key,changes in [("x",{}),("r",self.param_closed())]:
            with self.subTest(key=key),self.assertRaises(WorkbenchError):self.proposal(key,**changes)

    def test_fixture_bounds_use_whole_arc_and_tool_radius(self):
        # Arc endpoints lie at y=10; its crest (y=14) and nominal tool enter this clamp.
        self.change_fixture(clamps_stock=[[9.9,14.5,-2,10.1,15,1]])
        with self.assertRaises(WorkbenchError) as e:self.proposal("a",compensation="none")
        self.assertEqual(e.exception.code,"CONTOUR_JOB_CLAMP")
        self.change_fixture(clamps_stock=[],device_bounds=[0,0,-9,30,30,2])
        with self.assertRaises(WorkbenchError):self.proposal("l")
        self.change_fixture(clamps_stock=None)
        with self.assertRaises(WorkbenchError):self.proposal("l")

    def test_storage_authorship_recompute_and_confirm(self):
        result = self.proposal()
        with self.assertRaises(WorkbenchError):
            self.c.cam_commit(["l"],self.spec,plan_hash=result["calculation_hash"],request_id="no-direct",
                              **self.c.guard())
        stale = result["tree_preview_id"]; ticket = self.proposal()["tree_preview_id"]
        with self.assertRaises(WorkbenchError):self.c._commit_tree(stale)
        oid = self.c._commit_tree(ticket)["operation_id"]
        get = lambda: self.c.cam_get(self.c.document.id,oid)
        expected = get()["preview"]["levels"]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"contour.cad.json";save_project(self.c.document.drawing,path)
            other = Commands(); other.document.edit(read_project(path))
            self.assertEqual(other.cam_get(other.document.id,oid)["preview"]["levels"],expected)
        self.c.move_entities(["a"],(1,0),**self.c.guard());self.assertFalse(get()["stale"])
        self.c.move_entities(["l"],(0,1),**self.c.guard());self.assertIsNone(get()["preview"])
        refresh = self.c.preview_process_tree(dict(action="refresh",operation_id=oid),**self.c.guard())
        self.assertEqual(refresh["contour_job_review"]["start_work_mm"],[5,7])
        self.c._commit_tree(refresh["tree_preview_id"]);self.assertFalse(get()["stale"])
        self.c.undo(**self.c.guard());self.assertTrue(get()["stale"])
        self.assertIn(oid,process_catalog.references(self.c.document.drawing,"tool","mill",self.catalog))

    def test_mouse_preview_matches_shared_tree_and_input_edit_withdraws(self):
        from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.declared_contour_panel import open_contour_job
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w = WorkbenchWindow(Path(tmp))
            try:
                w.commands.document.edit(self.c.document.drawing);w.commands.select_entities(["l"]);w.show()
                dlg=open_contour_job(w);app.processEvents()
                for name,val in [("tool","mill..v1"),("intent","trace"),("direction","from_start"),("side","left")]:
                    box=dlg.findChild(QComboBox,"contour_job_"+name);box.setCurrentIndex(box.findData(val))
                for k in ("depth_mm","max_stepdown_mm","safety_z_mm"):
                    dlg.findChild(QLineEdit,"contour_job_"+k).setText(str(self.spec[k]))
                dlg.findChild(QPushButton,"commandPreview").click()
                token=w.commands._tree_ticket[3]
                self.assertEqual(w.commands._review_tree(token)["contour_job_review"],self.proposal()["contour_job_review"])
                dlg.findChild(QLineEdit,"contour_job_depth_mm").setText("3")
                self.assertIsNone(w.commands._tree_ticket)
            finally:
                w.hide();w.deleteLater();app.processEvents()
