"""The public first-run DXF and its documented offline settings stay reproducible."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import storage
from engraving.commands import Commands
from engraving.geometry import Arc, Line


ASSET = Path(__file__).resolve().parents[1] / "examples" / "r12-scroll-study.dxf"


class R12ScrollStudyTests(unittest.TestCase):
    def test_desktop_guide_values_form_a_named_plan_with_distinct_point_evidence(self):
        with TemporaryDirectory() as scratch:
            work = Path(scratch)
            source = work / ASSET.name
            source.write_bytes(ASSET.read_bytes())
            digest = sha256(source.read_bytes()).hexdigest()
            commands = Commands()

            # Same preflight reader and import options as the indexed desktop menu.
            options = dict(source_unit="mm", preserve_layer_state=True, track_r12_source_ordinals=True)
            preflight = storage.read_dxf(source, **options).r12_source_index
            self.assertEqual(preflight.source_sha256, digest)
            commands.import_dxf(source, **options, _previewed_source_sha256=digest, **commands.guard())
            source_id = commands.inspect_r12_source_index(**commands.guard())["source_id"]
            binding = {"source_id": source_id, "source_sha256": digest}
            originals = commands.inspect_r12_source_index(ordinals=[1, 2, 3], **binding, **commands.guard())
            self.assertEqual(originals["original_count"], 3)
            self.assertEqual([(r["ordinal"], r["original_type"], r["status"]) for r in originals["rows"]],
                             [(1, "LINE", "unchanged"), (2, "LINE", "unchanged"), (3, "ARC", "unchanged")])
            geometry = {e.id: e.geometry for e in commands.document.drawing.entities}
            self.assertEqual([geometry[r["original_id"]] for r in originals["rows"]], [
                Line((14, 13), (22, 13)), Line((14, 23), (27, 23)), Arc((22, 18), 5, 270, 0),
            ])

            proposals = [{"ordinal": n, "role": role} for n, role in ((1, "on_line"), (2, "ignore"), (3, "on_line"))]
            role_args = dict(proposals=proposals, **binding, **commands.guard())
            self.assertTrue(commands.review_r12_contour_roles(**role_args)["all_reviewable"])
            review = commands.preview_r12_contour_role_edit(**role_args)["preview"]
            commands.confirm_edit_transaction(review["preview_id"], review["plan_hash"], review["document_id"],
                                              review["revision"], review["selection_epoch"], True)

            origin, bounds = [10, 10], [0, 0, 22, 18]
            spec = {"mode": "on_line", "compensation": "none", "work_origin_mm": origin,
                    "stock_bounds_mm": bounds, "tool_diameter_mm": 2, "depth_mm": 1.5,
                    "max_stepdown_mm": 1, "safety_z_mm": 2}
            setup = {"units": "mm", "stock": {"stock_id": "study-stock", "bounds_work_mm": bounds, "thickness_mm": 4},
                     "tool": {"tool_id": "study-flat", "kind": "flat_end", "diameter_mm": 2},
                     "frame": {"frame_id": "study-frame", "origin_drawing_xy_mm": origin,
                               "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                     "sources": dict.fromkeys(("stock", "tool", "frame", *spec), "operator_confirmed")}
            request = dict(ordinals=[1, 3], spec=spec, setup=setup, intent="trace", **binding, **commands.guard())
            trial = commands.preview_r12_trace_toolpath(**request)
            self.assertEqual([r["ordinal"] for r in trial["r12_source"]["members"]], [1, 3])
            cut = [step for step in trial["steps"] if step["motion"] == "cut"]
            self.assertEqual([s["type"] for s in cut], ["line", "arc", "line", "arc"])
            self.assertEqual([s["sweep_deg"] for s in cut if s["type"] == "arc"], [90, 90])

            plan = commands.confirm_project_r12_trace_plan(name="卷草弧纹练习", model_hash=trial["model_hash"],
                                                           confirmed=True, **request)["plan"]
            project = work / "r12-scroll-study.cad.json"
            commands.save_project_as(project, **commands.guard())
            self.assertEqual(json.loads(project.read_bytes())["schema_version"], 23)
            source.rename(work / "not-at-original-path.dxf")
            commands.open_project(project, **commands.guard())
            self.assertEqual(commands.inspect_project_r12_trace_plan(**commands.guard())["plan"], plan)
            saved = dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **commands.guard())
            reread = commands.read_project_r12_trace_plan(**saved)
            self.assertEqual(reread["steps"], trial["steps"])

            result = commands.inspect_project_r12_trace_plan_points(**saved, review_hash=reread["review_hash"],
                                                                   points_work_xy_mm=[[15, 4], [6, 13]])
            samples = result["frames"][-1]["samples"]
            self.assertEqual([(s["status"], s["z_mm"]) for s in samples], [("lowered", -1.5), ("unreached", 0)])
            self.assertEqual({step["ordinal"] for step in result["cut_actions"]}, {3})
            self.assertIs(result["machine_ready"], False)
            self.assertIs(result["supports_export"], False)
