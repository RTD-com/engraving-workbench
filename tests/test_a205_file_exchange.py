"""Synthetic, public drawings only. Original-product/local acceptance is separate."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPlainTextEdit

from engraving import storage
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, Drawing, DrawingGroup, Entity, Layer, WorkbenchError
from engraving.geometry import BezierPath, CurveChain, CurveStep, DesignPoint, Ellipse, Line
from engraving.mcp_bridge import make_server


def design():
    return Drawing((Layer("0"), Layer("部件", 3), Layer("线", 5), Layer("空层")),
                   (Entity("marker", DesignPoint((3.75, -5.5)), "部件", 6),
                    Entity("edge", Line((-1., 8.), (11., 9.5)), "线", 3)),
                   groups=(DrawingGroup("group", "装配", ("marker", "edge")),))


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = Commands()
        self.c.document = Document(design())
        self.target = self.root / "test-exchange.dxf"

    def review(self, **kwargs):
        return self.c.review_file_exchange(**self.c.guard(), **kwargs)

    def test_matrix_separates_direction_role_and_project_version(self):
        result = self.review()
        rows = {r["id"]: r for r in result["formats"]}
        self.assertNotEqual(rows["dxf_2d"]["write"], rows["dxf_3d"]["write"])
        self.assertEqual(rows["eng_reference"]["read"], "reference_only")
        self.assertTrue(all(rows[key]["write"] == "none" for key in
                            ("eng_reference", "jdp_design", "surface_other", "other_process")))
        self.assertEqual(rows["surface_obj"]["write"], "derived_mesh")
        self.assertEqual(rows["cad_project"]["write"], "project")
        self.assertEqual(result["r12"]["geometry_types"], {"LINE": 1, "POINT": 1})

    def test_preflight_does_not_write_or_mutate_and_names_loss_not_geometry_failure(self):
        before, guard = self.c.document.drawing, self.c.guard()
        info = self.review()["r12"]
        self.assertTrue(info["representable"])
        self.assertTrue(info["has_project_data_loss"])
        self.assertFalse(info["write_performed"] or info["readback_verified"] or info["writes_toolpath"])
        self.assertEqual({r["code"]: r["count"] for r in info["losses"]}, {"groups": 1, "object_ids": 2})
        self.assertEqual(info["required_readback_unit"], "mm")
        self.assertFalse(info["file_declares_units"])
        self.assertIs(self.c.document.drawing, before)
        self.assertEqual(self.c.guard(), guard)
        self.assertFalse(list(self.root.iterdir()))

    def test_actual_whole_and_selected_readback_preserves_point_style_and_explicit_empty_layer(self):
        target = self.target
        report = self.review(layer_names=["空层", "部件"])["r12"]
        self.assertEqual(report["entity_count"], 1)
        self.assertEqual(report["layer_count"], 3)
        self.assertIn("unselected_objects", [r["code"] for r in report["losses"]])
        receipt = self.c.export_dxf(target, **self.c.guard(), layer_names=["部件", "空层", "部件"],
                                    expected_exchange_review=report["review_key"])
        self.assertTrue(receipt["exchange"]["readback_verified"])
        self.assertFalse(self.c.preflight_dxf(target)["ready_to_import"])
        d = storage.read_dxf(target, source_unit="mm", preserve_layer_state=True)
        self.assertEqual(d.entities[0].geometry, design().entities[0].geometry)
        self.assertEqual((d.entities[0].layer, d.entities[0].color), ("部件", 6))
        self.assertIn("空层", [r.name for r in d.layers])
        self.assertEqual(d.groups, ())
        self.assertNotEqual(d.entities[0].id, "marker")
        self.assertEqual(self.c.export_dxf(self.root/"all.dxf", **self.c.guard())["entity_count"], 2)

    def test_scope_key_not_transferable_and_no_overwrite_even_with_matching_review(self):
        key = self.review(layer_names=["线"])["r12"]["review_key"]
        with self.assertRaises(WorkbenchError) as caught:
            self.c.export_dxf(self.target, layer_names=["部件"], expected_exchange_review=key, **self.c.guard())
        self.assertEqual(caught.exception.code, "STALE_EXCHANGE_REVIEW")
        self.assertFalse(self.target.exists())
        self.target.write_bytes(b"keep-original")
        with self.assertRaises(WorkbenchError) as caught:
            self.c.export_dxf(self.target, layer_names=["线"], expected_exchange_review=key, **self.c.guard())
        self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(self.target.read_bytes(), b"keep-original")

    def test_native_curve_block_lists_are_bounded_no_automatic_flattening(self):
        bezier = BezierPath(((0, 0), (0, 2), (3, 2), (3, 0)))
        chain = CurveChain((0, 0), (CurveStep((5, 2), 0.5), CurveStep((6, 1))), False)
        rows = tuple(Entity(f"c{i}", chain) for i in range(12)) + (
            Entity("ellipse", Ellipse((1, 3), (2, 1), .4)), Entity("cubic", bezier))
        self.c.document = Document(Drawing(entities=rows))
        info = self.review()["r12"]
        counts = {b["code"]: b for b in info["blockers"]}
        self.assertEqual(set(counts), {"CURVE_CHAIN", "NATIVE_ELLIPSE", "BEZIER_CONTROLS"})
        self.assertEqual((counts["CURVE_CHAIN"]["count"], len(counts["CURVE_CHAIN"]["examples"])), (12, 8))
        with self.assertRaises(WorkbenchError):
            self.c.export_dxf(self.target, **self.c.guard())
        self.assertFalse(self.target.exists())

    def test_two_dimensional_scope_does_not_claim_to_preserve_grid(self):
        # Exercise the public JDP grid import with the existing synthetic payload generator.
        from test_s08_height_grid import bundled
        source = self.root / "working-input.jdp"
        source.write_bytes(bundled()[0])
        self.c.import_jdp_height_grid(source, 0, **self.c.guard())
        whole = self.review()["r12"]
        self.assertIn("HEIGHT_GRID", [r["code"] for r in whole["blockers"]])
        scoped = self.review(layer_names=["部件"])["r12"]
        self.assertTrue(scoped["representable"])
        self.assertIn("height_grids", [r["code"] for r in scoped["losses"]])
        self.assertEqual(len(self.c.document.drawing.height_grids), 1)
        self.assertFalse(self.target.exists())

    def test_unrepresentable_gbk_layer_is_not_replaced_with_question_mark(self):
        layer = Layer("木🪵")
        self.c.document = Document(Drawing((Layer("0"), layer), (Entity("p", DesignPoint((1, 2)), layer.name),)))
        self.assertEqual(self.review()["r12"]["blockers"][0]["code"], "LAYER_ENCODING")
        with self.assertRaises(WorkbenchError):
            self.c.export_dxf(self.target, **self.c.guard())
        self.assertFalse(self.target.exists())

    def test_changed_document_during_readback_cannot_publish_earlier_revision(self):
        original = storage._verify_dxf
        def change(d, path):
            original(d, path)
            self.c.create_line((0, 0), (20, 3), **self.c.guard())
        with patch.object(storage, "_verify_dxf", side_effect=change):
            with self.assertRaises(WorkbenchError) as caught:
                self.c.export_dxf(self.target, **self.c.guard())
        self.assertEqual(caught.exception.code, "STALE_DOCUMENT")
        self.assertFalse(list(self.root.iterdir()))

    def test_missing_conflicting_and_confirmed_units_never_inferred_from_extents(self):
        drawing = ezdxf.new("R2000")
        drawing.modelspace().add_line((1, 2), (2, 5))
        drawing.header["$INSUNITS"] = 1
        drawing.saveas(self.target)
        wrong = self.c.preflight_dxf(self.target, "mm")
        self.assertFalse(wrong["ready_to_import"])
        self.assertFalse(wrong["exchange_units"]["header_and_choice_agree"])
        self.assertEqual(wrong["units"]["error"]["code"], "UNIT_MISMATCH")
        right = self.c.preflight_dxf(self.target, "in")
        self.assertTrue(right["exchange_units"]["header_and_choice_agree"])
        self.assertEqual(right["units"]["scale_to_mm"], 25.4)
        self.assertFalse(right["exchange_effects"]["paperspace_checked"])
        self.assertFalse(right["exchange_effects"]["whole_dxf_fidelity_verified"])
        drawing.header["$INSUNITS"] = 0
        drawing.saveas(self.target)
        neither = self.c.preflight_dxf(self.target)
        self.assertTrue(neither["units"]["needs_source_unit"])
        self.assertIsNone(neither["exchange_units"]["header_and_choice_agree"])

    def test_sdk_uses_same_readonly_service_and_checked_export(self):
        async def scenario():
            server = make_server(self.root)
            def dispatch(workspace, name, params):
                return {"ok": True, "result": self.c.call_local(name, params, workspace)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                args = self.c.guard() | {"layer_names": ["线"]}
                ret = (await server.call_tool("review_file_exchange", args)).structured_content["result"]
                self.assertEqual(ret, self.review(layer_names=["线"]))
                out = await server.call_tool("export_dxf", args | {"expected_exchange_review": ret["r12"]["review_key"],
                                                                   "path": self.target.name})
                self.assertTrue(out.structured_content["result"]["exchange"]["readback_verified"])
        asyncio.run(scenario())

    def test_real_file_menu_cancel_and_confirm_do_not_change_source_project(self):
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        def cleanup():
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        self.addCleanup(cleanup)
        w.commands.document = Document(design())
        before = w.commands.document.drawing
        actions = {a.text(): a for a in w.actions()}
        seen = []
        def read_dialog(dialog):
            seen.append(dialog.findChild(QPlainTextEdit, "exchangeReviewText").toPlainText())
            return 0
        with patch.object(QDialog, "exec", read_dialog):
            actions["文件交换能力与损失预检…"].trigger()
        self.assertIn("不能写 JDP", seen[0])
        self.assertIn("分组与父子关系", seen[0])
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.target), "DXF")):
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                actions["导出 DXF"].trigger()
            self.assertFalse(self.target.exists())
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                actions["导出 DXF"].trigger()
        self.assertEqual(len(storage.read_dxf(self.target, "mm").entities), 2)
        self.assertIs(w.commands.document.drawing, before)
