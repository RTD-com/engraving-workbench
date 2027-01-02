"""Public synthetic checks only; authored for local execution, no machine data."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from engraving.commands import PUBLIC_TOOLS
from engraving.document import WorkbenchError


class ProcessReview(TestCase):
    def setUp(self):
        from test_a413_path_edit import PathEdits
        self.example=PathEdits()
        self.example.setUp()
        self.c=self.example.c
        self.op,self.other=self.example.jobs

    def read(self, request=None):
        return self.c.read_process_review(self.op,{} if request is None else request,**self.c.guard())

    def test_source_catalog_fixture_and_unknown_are_not_recipe_defaults(self):
        revision=self.c.guard()
        r=self.read()
        basis=r["parameter_basis"]
        self.assertEqual(basis["process_catalog_tools"][0]["reference"],"mill..v1")
        self.assertEqual(basis["process_catalog_tools"][0]["entry"]["dimensions_mm"]["diameter_mm"],1)
        self.assertEqual(basis["fixture"]["specification"]["clamps_stock"],[])
        self.assertIsNone(basis["material"]["reference"])
        missing={x["field"] for x in r["missing"]}
        self.assertTrue({"material_ref","holder_envelope","spindle_rpm","feed_mm_min"} <= missing)
        self.assertNotIn("clamps_stock",missing)
        self.assertFalse(r["machining_approved"])
        self.assertEqual(revision,self.c.guard())

    def test_changed_layer_count_from_design_and_additional_operation_only_after_confirmation(self):
        c=self.c;before=c.document.drawing
        request=dict(overrides={"max_stepdown_mm":.5}, changed_source_ids=["outline"])
        r=self.read(request)
        self.assertIs(before,c.document.drawing)
        self.assertEqual((r["baseline"]["metrics"]["layers"],r["candidate"]["metrics"]["layers"]),(2,4))
        self.assertEqual(r["metric_delta"]["layers"],2)
        self.assertEqual(r["impact"]["direct_source_dependents"][0]["operation_id"],self.op)
        self.assertEqual(r["impact"]["no_direct_source_match"],[self.other])
        self.assertEqual(r["impact"]["adjacent_operations_to_recheck"],[self.other])
        step=r["optional_desktop_handoff"];self.assertTrue(step["would_create_additional_operation"])
        self.assertIsNone(c._tree_ticket)
        ticket=c.preview_process_tree(step["specification"],**c.guard())
        self.assertIs(before,c.document.drawing)
        c._commit_tree(ticket["tree_preview_id"]) # explicitly emulate the separate desktop confirmation
        self.assertEqual(c.document.drawing.cam_operations[:-1],before.cam_operations)
        c.document.undo();self.assertEqual(c.document.drawing,before)
        self.assertNotIn("_commit_tree",PUBLIC_TOOLS)

    def test_rejected_alternative_reports_reason_without_discarding_baseline(self):
        r=self.read(dict(overrides={"depth_mm":150}))
        self.assertEqual(r["baseline"]["status"],"computed")
        self.assertEqual(r["candidate"]["status"],"rejected")
        self.assertIsNone(r["metric_delta"]);self.assertIsNone(r["optional_desktop_handoff"])
        self.assertFalse(r["candidate_material_checked"])

    def test_request_never_binds_foreign_sources_mutation_or_unusable_numbers(self):
        for req in ({"apply":True},{"changed_source_ids":["round"]},{"changed_source_ids":["outline","outline"]},
                    {"overrides":{"depth_mm":True}},{"overrides":{"depth_mm":float("nan")}},
                    {"overrides":{"tool_id":"mill..v2"}},{"material_frame":None}):
            with self.subTest(req=req),self.assertRaises(WorkbenchError):
                self.read(req)
        same=self.read(dict(overrides={"depth_mm":2}))
        self.assertEqual(same["hypothetical_changes"],[]);self.assertIsNone(same["optional_desktop_handoff"])

    def test_source_dependency_graph_includes_each_real_consumer_not_just_selection(self):
        c=self.c
        recipe=self.read()["parameter_basis"]["fields"]
        t=c.preview_process_tree(dict(action="create_planar",entity_ids=["outline"],parameters=recipe),**c.guard())
        extra=c._commit_tree(t["tree_preview_id"])["operation_id"]
        r=self.read(dict(changed_source_ids=["outline"]))
        self.assertEqual([x["operation_id"] for x in r["impact"]["direct_source_dependents"]],[self.op,extra])
        self.assertEqual(r["impact"]["no_direct_source_match"],[self.other])
        self.assertEqual(r["impact"]["adjacent_operations_to_recheck"],[])

    def test_stale_disabled_and_missing_evidence_return_no_comparison(self):
        c=self.c;drawing=c.document.drawing;old=c.guard()
        c.document.edit(replace(drawing,cam_operations=(replace(drawing.cam_operations[0],enabled=False),
                                                        *drawing.cam_operations[1:])))
        with self.assertRaises(WorkbenchError):
            c.read_process_review(self.op,{},**old)
        r=self.read(dict(overrides={"depth_mm":1}))
        self.assertEqual(r["baseline"]["reason"],"disabled");self.assertIsNone(r["optional_desktop_handoff"])
        c.document.edit(replace(drawing,fixture_setup_json=None))
        r=self.read()
        self.assertIn("clamps_stock",[v["field"] for v in r["missing"]])
        self.assertEqual(r["baseline"]["reason"],"stale")

    def test_manual_template_is_not_silently_applied_to_new_native_recipe(self):
        a=self.example
        a.commit(dict(action="template",name="root",parent=None,fields={"pieces":2}))
        a.commit(dict(action="template",name="child",parent="root",fields={"depth_mm":1.5}))
        a.commit(a.spec(template="child",fields={"pieces":3}))
        r=self.read(dict(overrides={"max_stepdown_mm":.5}))
        manual=r["parameter_basis"]["path_edit_intents"][0]
        self.assertEqual([t["name"] for t in manual["parent_first"]],["root","child"])
        self.assertEqual(manual["overrides"],{"pieces":3});self.assertFalse(manual["applied_to_comparison"])
        self.assertFalse(manual["source_check"]["conflict"])
        self.assertEqual(r["candidate"]["metrics"]["bottom_z_mm"],-2)
        self.assertFalse(r["impact"]["edited_path_and_stock_proofs_inherited"])

    def test_material_evidence_is_baseline_bound_not_candidate_proof(self):
        from test_a414_material_frame import MaterialFrame
        x=MaterialFrame();x.setUp()
        f=dict(nx=2,ny=2,cursor=0,reference_z_mm=-.25,holders={})
        r=x.c.read_process_review(x.op,dict(material_frame=f,overrides={"depth_mm":2}),**x.c.guard())
        original=x.read(0,nx=2,ny=2)
        self.assertEqual(r["baseline_material_frame"]["model_hash"],original["model_hash"])
        self.assertEqual(r["baseline_material_frame"]["holder_unknown_tools"],[x.tool])
        self.assertFalse(r["candidate_material_checked"])

    def test_ball_alternatives_from_same_grid_without_assuming_rough_stock(self):
        from test_a410_relief_finish_zones import Finishing
        x=Finishing();x.build()
        finish=dict(ball_tool_ref="ball_end..v1",stepover_mm=1,max_span_mm=1,safety_z_mm=2,zone="all",grade_threshold=.1)
        r=x.c.read_process_review(x.op,dict(ball_finish=finish,overrides={"zone":"steep"}),**x.c.guard())
        self.assertEqual(r["baseline"]["basis"],"same_grid_independent_ball_finish")
        self.assertFalse(r["candidate"]["rough_stock_assumed_removed"])
        self.assertLess(r["metric_delta"]["selected"],0);self.assertIsNone(r["optional_desktop_handoff"])

    def test_actual_mcp_forwarding_is_read_only_business_and_catalog_contains_peer(self):
        from engraving import mcp_bridge
        class Capture:
            def strict_tool(self,fn):
                if fn.__name__=="read_process_review":self.review=fn
                return fn
            def tool(self,**_):return self.strict_tool
        registry=Capture();ws=Path(".")
        mcp_bridge._register_tools(registry,ws)
        def forward(workspace,name,args):
            self.assertEqual(workspace,ws);self.assertEqual(name,"read_process_review")
            return getattr(self.c,name)(**args)
        with patch.object(mcp_bridge,"request_tool",side_effect=forward):
            self.assertEqual(registry.review(self.op,{},**self.c.guard()),self.read())
        self.assertIn("read_process_review",PUBLIC_TOOLS)
        self.assertNotIn("commit_process_review",PUBLIC_TOOLS)

    def test_desktop_assistant_and_menu_open_same_guarded_report(self):
        from PySide6.QtWidgets import QApplication,QComboBox,QDialog,QPlainTextEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w=WorkbenchWindow(Path(tmp));w.commands.document.edit(self.c.document.drawing)
            try:
                cat=w.command_catalog()
                self.assertEqual(cat["desktop"]["cam.process_review"]["mcp"],["read_process_review"])
                self.assertEqual(cat["mcp_tools"]["read_process_review"]["desktop_entries"],["cam.process_review"])
                self.assertFalse([p for p in cat["problems"] if "cam.process_review" in p["detail"]])
                w.show();w.assistant_dock.show_from_menu(True);app.processEvents()
                w.assistant_dock.findChild(QPushButton,"a219AssistantProcessReview").click();app.processEvents()
                d=next(x for x in w.findChildren(QDialog) if x.windowTitle()=="AI 工艺复核（只读）" and x.isVisible())
                targets=d.findChild(QComboBox,"processReviewOperation");targets.setCurrentIndex(1)
                d.findChild(QPushButton,"processReviewRead").click()
                output=d.findChild(QPlainTextEdit,"processReviewEvidence")
                self.assertEqual(json.loads(output.toPlainText()),w.commands.read_process_review(self.op,{},**w.commands.guard()))
                targets.setCurrentIndex(2);self.assertFalse(output.toPlainText())
                self.assertFalse(d.findChild(QPushButton,"processReviewHandoff").isEnabled());d.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
