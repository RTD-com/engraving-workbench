"""Offline synthetic A317 contract. Never depends on private inputs or a reference reader."""
import asyncio
from hashlib import sha256
from pathlib import Path
from struct import pack, pack_into, unpack_from
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, WorkbenchError
from engraving.height_grid import SOURCE_Z
from engraving.jdp_bundle_panel import open_bundle
from engraving.mcp_bridge import make_server
from test_s07_jdp_sections import COLOR, GRID, edge, framed, relief_payload, sample


class CombinedImport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "mixed.jdp"
        self.c = Commands()

    def source(self, data=None):
        raw, starts = sample(unknown_path=True) if data is None else data
        self.path.write_bytes(raw)
        return sha256(raw).hexdigest(), starts

    def preview(self, **kwargs):
        return self.c.call_local("preview_jdp_design_bundle", dict(path=self.path.name, **self.c.guard()) | kwargs,
                                 self.root)

    def commit(self, proposal):
        self.c._commit_jdp_bundle(proposal["jdp_bundle_preview_id"])

    def test_native_reopen_without_original_keeps_groups_design_and_raw_grid(self):
        digest, starts = self.source(); c = self.c
        with patch("engraving.jdp_sections.inspect_jdp_reference_path", side_effect=AssertionError("not design")):
            proposal = self.preview(source_sha256=digest)
        self.assertEqual(c.document.drawing, Drawing())
        self.assertEqual((proposal["planar_entities"], proposal["groups"], proposal["excluded_stored_paths"]),
                         (5, 2, 1))
        self.assertFalse(proposal["validates_recorded_paths"]); self.assertFalse(proposal["creates_operations"])
        self.assertEqual(proposal["relief_grids"][0]["index_path"], [0])
        self.commit(proposal); original = c.document.drawing
        self.assertEqual([x.name for x in original.layers], ["NotAPathName", "StockArt", "MeshOnly", "0"])
        self.assertEqual([e.geometry.vertices[0].x for e in original.entities], [10,-6,23,-20,8])
        root, child = original.groups; ids = tuple(e.id for e in original.entities)
        self.assertEqual((root.entity_ids,child.parent_id,child.entity_ids), ((ids[0],ids[3]),root.id,ids[1:3]))
        self.assertEqual(original.sources[0].entity_ids, ids)
        self.assertEqual(original.sources[0].id, f"jdp.{digest}")
        hist=c.inspect_project_jdp_sources(**c.guard(),source_id=original.sources[0].id)["history"]
        self.assertEqual(hist["original_file_identity"],digest);self.assertIsNone(hist["omitted_recorded_path_count"])
        self.assertEqual(original.cam_operations, ())
        g, = original.height_grids
        self.assertEqual(g.design_origin.import_id, f"jdp.{digest}.{starts['grid']:x}")
        self.assertEqual((g.nx,g.ny,g.origin_xy_mm,g.pitch_xy_mm,g.z_basis,g.z_datum_mm),
                         (3,2,(-11,9),(.75,1.5),SOURCE_Z,None))
        self.assertEqual((g.elevations,g.color_triplets,g.color_marker_raw), (pack("<6f",*GRID[0],*GRID[1]),COLOR,0x987))
        c.undo(**c.guard()); self.assertEqual(c.document.drawing,Drawing())
        c.redo(**c.guard()); self.assertEqual(c.document.drawing,original)
        out=self.root/"design.cad.json";c.save_project_as(out,**c.guard());self.path.unlink()
        c.open_project(out,**c.guard()); self.assertEqual(c.document.drawing,original)
        with self.assertRaises(WorkbenchError):self.commit(proposal)

    def test_only_reliefs_distinct_addressed_sources_and_unknown_depth(self):
        digest, at = self.source(framed([("F", [("g",256,relief_payload()),("h",256,relief_payload())])]))
        p = self.preview(); rows = p["relief_grids"]
        self.assertEqual([r["index_path"] for r in rows], [[0],[1]])
        self.assertEqual([r["offset"] for r in rows], [at["g"],at["h"]])
        self.commit(p); d=self.c.document.drawing;self.assertFalse(d.entities)
        self.assertEqual([g.design_origin.import_id for g in d.height_grids],
                         [f"jdp.{digest}.{at[k]:x}" for k in ("g","h")])
        self.assertEqual(len({g.id for g in d.height_grids}),2)
        self.assertTrue(all(g.z_basis==SOURCE_Z and g.z_datum_mm is None for g in d.height_grids))

    def test_paths_without_design_reject_empty_design(self):
        self.source(framed([("Detail", [("only",19,None)])]))
        with self.assertRaises(WorkbenchError) as e:self.preview()
        self.assertEqual(e.exception.code,"NO_JDP_DESIGN");self.assertIsNone(self.c._jdp_bundle)

    def test_unknown_or_nonfinite_late_record_never_imports_known_prefix(self):
        broken=framed([("Draft",[("early",256,relief_payload()),("g",17,[("ok",*edge(2)),("bad",98,b"?")])])])
        raw,starts=sample();pack_into("<I",raw,starts["grid"]+104,0x7fc00000)
        for data,code in ((broken,"UNSUPPORTED_JDP_RECORD"),((raw,starts),"INVALID_FILE")):
            with self.subTest(code=code):
                self.source(data)
                with self.assertRaises(WorkbenchError) as err:self.preview()
                self.assertEqual(err.exception.code,code)
                self.assertIn("0x",str(err.exception));self.assertIsNone(self.c._jdp_bundle)
                self.assertEqual(self.c.document.drawing,Drawing())

    def test_unknown_tail_declaration_is_not_assumed_harmless(self):
        raw, starts=sample();pack_into("<I",raw,len(raw)-4,971)
        self.source((raw,starts))
        with self.assertRaisesRegex(WorkbenchError,"971"):self.preview()
        self.assertEqual(self.c.document.drawing,Drawing())

    def test_aggregate_grid_capacity_all_or_nothing(self):
        self.source(framed([("One",[("g",256,relief_payload())]),("Two",[("h",256,relief_payload())])]))
        with patch("engraving.jdp_design_bundle.MAX_HEIGHT_SAMPLES",11), self.assertRaises(WorkbenchError) as e:
            self.preview()
        self.assertEqual(e.exception.code,"HEIGHT_GRID_LIMIT");self.assertIsNone(self.c._jdp_bundle)
        with patch("engraving.jdp_design_bundle.MAX_HEIGHT_SAMPLES",12):
            self.assertEqual(self.preview()["height_samples"],12)

    def test_confirmation_checks_source_and_scope_identity(self):
        self.source(); p=self.preview(); q=self.preview()
        self.c._drop_jdp_bundle(p["jdp_bundle_preview_id"])
        with self.assertRaises(WorkbenchError):self.commit(p)
        self.assertEqual(self.c._review_jdp_bundle(q["jdp_bundle_preview_id"]),q)
        self.source(framed([("Other",[("one",*edge(100))])]))
        with self.assertRaises(WorkbenchError):self.commit(q)
        self.assertEqual(self.c.document.drawing,Drawing());self.assertIsNone(self.c._jdp_bundle)
        p=self.preview();self.c.create_line([1,2],[3,4],**self.c.guard())
        before=self.c.document.drawing
        with self.assertRaises(WorkbenchError):self.commit(p)
        with self.assertRaises(WorkbenchError) as err:self.preview()
        self.assertEqual(err.exception.code,"BLANK_PROJECT_REQUIRED");self.assertIs(self.c.document.drawing,before)

    def test_workspace_and_explicit_digest_guards(self):
        self.source()
        with self.assertRaises(WorkbenchError):self.preview(path="../outside.jdp")
        with self.assertRaises(WorkbenchError) as mismatch:self.preview(source_sha256="0"*64)
        self.assertEqual(mismatch.exception.code,"JDP_SOURCE_CHANGED")
        self.assertIsNone(self.c._jdp_bundle);self.assertEqual(self.c.document.drawing,Drawing())

    def test_imported_source_unchanged_through_local_sculpt_undo_redo_and_reopen(self):
        self.source();self.commit(self.preview());c=self.c;original=c.document.drawing;g,=original.height_grids
        init=c.preview_sculpt_layers("initialize",g.id,**c.guard());c._commit_sculpt(init["sculpt_preview_id"])
        before=c.document.drawing;scope=c.inspect_sculpt_handoff(c.document.id)
        x=g.origin_xy_mm[0]+g.pitch_xy_mm[0];y=g.origin_xy_mm[1]
        pick=c.select_sculpt_handoff(**c.guard(),selection_epoch=scope["selection_epoch"],
            scope_generation=scope["scope_generation"],grid_id=init["result_id"],layer="composite",
            box_xy_mm=[x,y,x,y+g.pitch_xy_mm[1]],start_xy_mm=[x-g.pitch_xy_mm[0],y],
            end_xy_mm=[x+g.pitch_xy_mm[0],y],samples=3)
        args=dict(c.guard(), scope_id=pick["opened_sculpt_scope_id"],target_height_mm=5)
        with self.assertRaises(WorkbenchError):c.preview_sculpt_handoff(**args,cell=[0,0])
        p=c.preview_sculpt_handoff(**args,cell=[0,1])
        self.assertEqual((p["changed_points"],p["section_report"][1]["after_mm"]),(1,5))
        self.assertIs(before,c.document.drawing);c._commit_sculpt(p["sculpt_preview_id"])
        after=c.document.drawing;src,edit=after.height_grids
        self.assertEqual(src,g); self.assertEqual((after.groups,after.entities,after.sources),
                                                  (original.groups,original.entities,original.sources))
        self.assertEqual(unpack_from("<f",edit.elevations,4),(5,))
        self.assertEqual(edit.elevations[:4]+edit.elevations[8:],g.elevations[:4]+g.elevations[8:])
        self.assertFalse(after.cam_operations);c.undo(**c.guard());self.assertEqual(c.document.drawing,before)
        c.redo(**c.guard());self.path.unlink()
        out=self.root/"edited.cad.json";c.save_project_as(out,**c.guard());c.open_project(out,**c.guard())
        self.assertEqual(c.document.drawing,after)

    def test_external_preview_review_cancel_repreview_and_desktop_commit(self):
        self.source();app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root);self.c=w.commands
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        async def ask():
            def dispatch(ws,n,a):return {"ok":True,"result":self.c.call_local(n,a,ws)}
            with patch("engraving.mcp_bridge.request_tool",side_effect=dispatch):
                ret=await make_server(self.root).call_tool("preview_jdp_design_bundle",dict(path=self.path.name,**self.c.guard()))
                return ret.structured_content["result"]
        for cancel in (True,False):
            proposal=asyncio.run(ask());dlg=open_bundle(w,review=True)
            btn={b.text():b for b in dlg.findChildren(QPushButton)};self.assertFalse(btn["确定"].isEnabled())
            btn["预览"].click();self.assertIn(proposal["source_sha256"],dlg.findChild(QPlainTextEdit).toPlainText())
            self.assertEqual(self.c.document.drawing,Drawing());btn["取消" if cancel else "确定"].click()
            self.assertIsNone(self.c._jdp_bundle)
        self.assertEqual(len(self.c.document.drawing.entities),5)
        self.assertNotIn("_commit_jdp_bundle",PUBLIC_TOOLS)
        self.assertNotIn("confirm_jdp_design_bundle",PUBLIC_TOOLS)
