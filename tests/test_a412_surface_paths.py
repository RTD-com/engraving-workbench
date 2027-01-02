"""Synthetic A412 contracts. No proprietary designs, files or equipment."""
import asyncio
import json
from dataclasses import replace
from math import hypot, pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from engraving.basic_surface import SurfaceRecipe
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Line, Polyline, Vertex
from engraving.spatial_design import SpatialObject, Origin
from engraving.storage import read_project, save_project
from engraving.surface_paths import build


def obj(id, kind, vertices, faces=()):
    return SpatialObject(id, kind, Origin("authored"), vertices, faces)


def patch_drawing(vertices=None):
    face = obj("face","bilinear_patch",vertices or ((0,0,0),(4,0,0),(4,2,8),(0,2,0)))
    return Drawing(spatial_objects=(face,),entities=(Entity("pen",Line((0,0),(4,2))),))


def spin(radius=2, end_radius=None, lo=0, hi=360, axis=1):
    src = obj("generator","line",((3,7+radius,5),(9,7+(end_radius if end_radius is not None else radius),5)))
    r = SurfaceRecipe("face","revolve",(src.id,),(src.vertices,), vector=(axis,0,0),origin_mm=(8,7,5),
                      start_deg=lo,end_deg=hi,segments=8)
    return Drawing(spatial_objects=(src,r.geometry),surface_recipes=(r,),
                   entities=(Entity("pen",Line((20,13),(26,13+pi))),))


def spec(mode="project", **changes):
    base = dict(mode=mode,surface_id="face",depth_mm=.25,chord_tol_mm=.02)
    if mode=="project":
        base.update(entity_id="pen",face_index=None)
    elif mode=="wrap":
        base.update(entity_id="pen",flat_origin_mm=[20,13])
    else:
        base.update(axial_range_mm=[1,5],angle_range_deg=[0,180],row_count=3,alternating=True)
    return base|changes


class SurfacePaths(TestCase):
    def test_warped_patch_exact_saddle_and_chord_error(self):
        d=patch_drawing()
        rows=build(d,spec())["paths_design_xyz_mm"]
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertGreater(len(row),2)
        self.assertEqual((row[0],row[-1]),((0,0,-.25),(4,2,7.75)))
        for a,b in zip(row,row[1:]):
            x=(a[0]+b[0])/2
            self.assertAlmostEqual(a[2],.5*a[0]**2-.25)
            self.assertLessEqual(abs(.5*x*x-.25-(a[2]+b[2])/2),.02)
        rev=replace(d,entities=(Entity("pen",Line((4,2),(0,0))),))
        self.assertEqual(build(rev,spec())["paths_design_xyz_mm"][0],row[::-1])
        with self.assertRaises(ValueError):build(d,spec(chord_tol_mm=1e-10))

    def test_changing_surface_changes_contacts_not_source_positions(self):
        d=patch_drawing(((0,0,3),(4,0,7),(4,2,11),(0,2,7)))
        self.assertEqual(build(d,spec())["paths_design_xyz_mm"],[[(0,0,2.75),(4,2,10.75)]])
        self.assertEqual(d.entities[0].geometry,Line((0,0),(4,2)))
        with self.assertRaises(ValueError):
            build(replace(d,entities=(Entity("pen",Line((0,0),(5,2))),)),spec())

    def test_convex_trapezium_and_triangle_winding(self):
        d=patch_drawing(((0,0,0),(5,0,5),(4,2,6),(0,2,2)))
        self.assertEqual(build(d,spec())["paths_design_xyz_mm"][0][-1],(4,2,5.75))
        tris=obj("face","triangle_mesh",((0,0,1),(6,0,7),(0,3,4)),((0,2,1),))
        d=replace(d,spatial_objects=(tris,),entities=(Entity("pen",Line((0,0),(2,2))),))
        self.assertEqual(build(d,spec(face_index=0))["paths_design_xyz_mm"][0][-1],(2,2,4.75))
        for bad in (None,True,1):
            with self.assertRaises(ValueError):build(d,spec(face_index=bad))

    def test_wrap_uses_design_radius_and_continuous_helix(self):
        d=spin()
        row=build(d,spec("wrap"))["paths_design_xyz_mm"][0]
        self.assertGreater(len(row),2)
        self.assertEqual(row[0],(3,8.75,5))
        self.assertAlmostEqual(row[-1][0],9)
        self.assertAlmostEqual(row[-1][1],7)
        self.assertAlmostEqual(row[-1][2],6.75)
        for a,b in zip(row,row[1:]):
            self.assertAlmostEqual(hypot(a[1]-7,a[2]-5),1.75)
            deficit=1.75-hypot((a[1]+b[1])/2-7,(a[2]+b[2])/2-5)
            self.assertLessEqual(deficit,.02)
        neg=build(spin(axis=-1),spec("wrap"))["paths_design_xyz_mm"][0][-1]
        self.assertAlmostEqual(neg[2],3.25)
        # Offset is radial, not a vertical translation of the initial line.
        self.assertAlmostEqual(neg[1],7)

    def test_rows_seam_direction_and_no_connections(self):
        d=spin()
        rep=build(d,spec("rotate"))
        rows=rep["paths_design_xyz_mm"]
        self.assertEqual(rows,[[(4,8.75,5),(8,8.75,5)],[(8,7,6.75),(4,7,6.75)],
                               [(4,5.25,5),(8,5.25,5)]])
        loop=build(d,spec("rotate",angle_range_deg=[360,0],row_count=4,alternating=False))
        starts=[r[0] for r in loop["paths_design_xyz_mm"]]
        self.assertEqual(len(set(starts)),4)
        self.assertEqual(starts[1],(4,7,3.25))
        self.assertFalse(any(rep[k] for k in ("machine_output_allowed","links_generated","tool_reach_verified")))

    def test_refuses_unsupported_and_partial_instead_of_extrapolation(self):
        d=spin()
        bad=[(spin(end_radius=3),spec("wrap")), (d,spec(face_index=0)), (d,spec("wrap",depth_mm=2)),
             (spin(hi=45),spec("wrap")), (d,spec("rotate",angle_range_deg=[0,361])),
             (d,spec("rotate",axial_range_mm=[0,7])), (d,spec("rotate",row_count=True)),
             (d,spec("wrap",spindle_rpm=1)), (d,spec("project",face_index=0))]
        d=replace(d,spatial_objects=d.spatial_objects[1:])
        bad.append((d,spec("wrap")))
        for geom,arg in bad:
            with self.subTest(arg=arg),self.assertRaises(ValueError):build(geom,arg)

    def test_visibility_exclusions_closure_and_real_bulges(self):
        d=patch_drawing()
        pts=(Vertex(0,0),Vertex(1,0),Vertex(1,1))
        d=replace(d,entities=(Entity("pen",Polyline(pts,closed=True)),))
        row=build(d,spec())["paths_design_xyz_mm"][0]
        self.assertEqual(row[0],row[-1])
        self.assertIn((1,0,-.25),row)
        for wrong in (replace(d,contour_roles=(("pen","ignore"),)),
                      replace(d,layers=(Layer("0",off=True),)),
                      replace(d,entities=(Entity("pen",Polyline((Vertex(0,0,.3),Vertex(3,1)))),))):
            with self.assertRaises(ValueError):build(wrong,spec())

    def test_cli_guard_persistence_and_selection_are_read_only(self):
        c=Commands()
        c.document.edit(spin())
        d=c.document.drawing
        guard=c.guard()
        c.select_entities(["pen"])
        before=(c.document.revision,c.document.selection,c.document.drawing)
        want=c.read_surface_paths(spec("wrap"),**guard)
        self.assertEqual(before,(c.document.revision,c.document.selection,c.document.drawing))
        self.assertFalse(c.document.drawing.cam_operations)
        self.assertIn("read_surface_paths",PUBLIC_TOOLS)
        with TemporaryDirectory() as td:
            path=Path(td)/"object.cad.json"
            save_project(d,path)
            c.document.edit(read_project(path))
            with self.assertRaises(WorkbenchError):c.read_surface_paths(spec("wrap"),**guard)
            self.assertEqual(c.read_surface_paths(spec("wrap"),**c.guard())["paths_design_xyz_mm"],
                             want["paths_design_xyz_mm"])

    def test_manual_and_mcp_present_the_same_points(self):
        from PySide6.QtWidgets import QApplication,QDialog,QLineEdit,QPlainTextEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as td:
            root=Path(td)
            w=WorkbenchWindow(root)
            try:
                c=w.commands
                c.document.edit(patch_drawing())
                next(a for a in w.actions() if a.text()=="曲面投影、旋转与包裹…").trigger()
                dlg=next(d for d in w.findChildren(QDialog) if d.windowTitle()=="曲面投影、旋转与包裹（离线）")
                dlg.findChild(QLineEdit,"surface_path_depth").setText("0.25")
                dlg.findChild(QLineEdit,"surface_path_tol").setText("0.02")
                dlg.findChild(QPushButton,"surface_path_read").click()
                out=dlg.findChild(QPlainTextEdit,"surface_path_result")
                manual=json.loads(out.toPlainText())
                async def external():
                    server=make_server(root)
                    with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                               {"ok":True,"result":c.call_local(n,data,ws)}):
                        return (await server.call_tool("read_surface_paths",
                                dict(specification=spec(),**c.guard()))).structured_content["result"]
                ai=asyncio.run(external())
                self.assertEqual(manual,json.loads(json.dumps(ai)))
                dlg.findChild(QLineEdit,"surface_path_tol").setText("0.1")
                self.assertFalse(out.toPlainText())
                dlg.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
