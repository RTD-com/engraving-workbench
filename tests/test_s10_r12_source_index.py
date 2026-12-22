"""Synthetic S10 native R12 ordinal provenance, not sample or machine acceptance."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving import r12_source_index as origin, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError


def write_drawing(path, offset=0):
    dxf = ezdxf.new("R12")
    m = dxf.modelspace()
    for a, b in [((0, 0), (5, 0)), ((5, 0), (5, 8)), ((8, 3), (12, 4)), ((8, 3), (12, 4))]:
        m.add_line((a[0] + offset, a[1]), (b[0] + offset, b[1]))
    m.add_arc((offset + 8, 8), 1, 340, 20)
    m.add_polyline2d([(offset + 10, 8, -.5), (offset + 11, 8, .5), (offset + 11, 9, 0)], format="xyb", close=True)
    m.add_circle((offset - 2, 11), 2)
    dxf.saveas(path)
    return path


class R12OrdinalTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = write_drawing(self.root / "drawing.dxf")
        self.c = Commands()

    def load(self, path=None, track=True, **kw):
        return self.c.import_dxf(path or self.path, source_unit="mm", track_r12_source_ordinals=track,
                                 **kw, **self.c.guard())

    def header(self):
        return self.c.inspect_r12_source_index(**self.c.guard())

    def query(self, ordinals, header=None):
        h = header if header is not None else self.header()
        return self.c.inspect_r12_source_index(source_id=h["source_id"], source_sha256=h["source_sha256"],
                                               ordinals=ordinals, **self.c.guard())["rows"]

    def code(self, code, fun):
        with self.assertRaises(WorkbenchError) as ex:
            fun()
        self.assertEqual(ex.exception.code, code)

    def test_coincident_lines_near_and_far_join_removes_one_id_never_shifts_ordinals(self):
        for i, offset in enumerate((0, 975163.125)):
            with self.subTest(offset=offset):
                self.c = Commands()
                write_drawing(self.path, offset)
                self.load()
                header = self.header()
                original_hash = sha256(self.path.read_bytes()).hexdigest()
                self.assertEqual((header["source_sha256"], header["original_count"], header["rows"]),
                                 (original_hash, 7, []))
                self.assertFalse(header["authenticated"])
                ids = [e.id for e in self.c.document.drawing.entities]
                before = self.query([4, 3, 1, 2])
                self.assertEqual([r["original_id"] for r in before], [ids[3], ids[2], ids[0], ids[1]])
                self.assertEqual(before[0]["geometry_sha256"], before[1]["geometry_sha256"])
                self.assertEqual([r["status"] for r in before], ["unchanged"] * 4)
                self.assertEqual([r["original_type"] for r in self.query([5, 6, 7])], ["ARC", "POLYLINE", "CIRCLE"])
                spec = {"operation": "join", "entity_ids": ids[:2]}
                if hasattr(self.c, "preview_contour_repair"):
                    approval = self.c.preview_contour_repair(spec, **self.c.guard())
                    self.c.confirm_contour_repair(spec, approval["confirmation_token"], **self.c.guard())
                else:
                    self.c.join_contours(ids[:2], **self.c.guard())
                self.assertEqual(self.c.document.drawing.entities[2].id, ids[3])  # current #3 is original #4
                after = self.query([4, 3, 1, 2], header)
                self.assertEqual([r["status"] for r in after], ["unchanged", "unchanged", "modified", "missing"])
                self.assertEqual([r["current_id"] for r in after], [ids[3], ids[2], ids[0], None])
                self.assertIsNone(after[3]["current_geometry_sha256"])
                self.c.undo(**self.c.guard())
                self.assertEqual(self.query([4, 3, 1, 2], header), before)
                self.c.redo(**self.c.guard())
                self.assertEqual(self.query([4, 3, 1, 2], header), after)
                with_roles = hasattr(self.c, "set_contour_roles")
                if with_roles:
                    self.c.set_contour_roles([{"entity_id": ids[2], "role": "ignore"}], **self.c.guard())
                out = self.root / f"joined{i}.cad.json"
                self.c.save_project_as(out, **self.c.guard())
                data = json.loads(out.read_bytes())
                self.assertEqual((data["schema_version"], data["design_schema_version"]), (22, 7 if with_roles else 4))
                self.c.open_project(out, **self.c.guard())
                self.assertEqual(self.query([4, 3, 1, 2], header), after)
                if with_roles:
                    self.assertEqual(self.c.document.drawing.contour_roles, ((ids[2], "ignore"),))
                self.assertEqual(sha256(self.path.read_bytes()).hexdigest(), original_hash)

    def test_each_import_gets_its_own_identity_even_when_file_bytes_match(self):
        self.load()
        first, ids = self.header(), [e.id for e in self.c.document.drawing.entities]
        self.load()
        second = self.header()
        self.assertEqual(first["source_sha256"], second["source_sha256"])
        self.assertNotEqual(first["source_id"], second["source_id"])
        self.assertFalse(set(ids) & {e.id for e in self.c.document.drawing.entities})
        self.code("R12_SOURCE_MISMATCH", lambda: self.query([1], first))
        self.path.write_bytes(b"999\ncomment only\n" + self.path.read_bytes())
        self.load()
        third = self.header()
        self.assertNotEqual(second["source_sha256"], third["source_sha256"])
        self.code("R12_SOURCE_MISMATCH", lambda: self.query([3], third | {"source_sha256": second["source_sha256"]}))
        self.assertEqual(self.query([3])[0]["original_id"], self.c.document.drawing.entities[2].id)

    def test_snapshot_is_the_bytes_actually_parsed_not_a_second_path_read(self):
        path_b = write_drawing(self.root / "other.dxf", 100)
        a, b = self.path.read_bytes(), path_b.read_bytes()
        reader = storage._dxf_input

        def change_path(path, **kwargs):
            self.assertEqual(kwargs["snapshot"], a)
            self.path.write_bytes(b)
            return reader(path, **kwargs)

        with patch.object(storage, "_dxf_input", side_effect=change_path):
            self.load()
        self.assertEqual(self.header()["source_sha256"], sha256(a).hexdigest())
        self.assertEqual(self.c.document.drawing.entities[0].geometry.start, (0, 0))
        # A preflight guard must compare against the tracked snapshot, even if outer path checks pass.
        baseline = self.c.guard()
        with patch.object(storage, "require_dxf_source"):
            self.code("DXF_SOURCE_CHANGED", lambda: self.load(_previewed_source_sha256=sha256(a).hexdigest()))
        self.assertEqual(self.c.guard(), baseline)

    def test_ordinary_legacy_import_has_no_guess_even_if_its_order_looks_plausible(self):
        self.load()
        h = self.header()
        self.load(track=False)
        out = self.root / "ordinary.cad.json"
        self.c.save_project_as(out, **self.c.guard())
        self.assertEqual(json.loads(out.read_bytes())["schema_version"], 4)
        self.c.open_project(out, **self.c.guard())
        for kwargs in ({}, {"source_id": h["source_id"], "source_sha256": h["source_sha256"], "ordinals": [3]}):
            report = self.c.inspect_r12_source_index(**kwargs, **self.c.guard())
            self.assertEqual((report["status"], report["reason"], report["rows"]),
                             ("unknown", "no_recorded_source_index", []))

    def test_unsupported_imports_refuse_atomically_no_partial_index(self):
        self.load()
        guard, drawing = self.c.guard(), self.c.document.drawing
        self.code("R12_SOURCE_INDEX_UNAVAILABLE", lambda: self.load(flatten_translated_blocks=True))
        self.code("R12_SOURCE_INDEX_UNAVAILABLE", lambda: self.load(spline_tolerance_mm=.02))
        for kind in ("insert", "paper", "empty", "nonr12"):
            path = self.root / f"{kind}.dxf"
            dxf = ezdxf.new("R2000" if kind == "nonr12" else "R12")
            if kind != "empty":
                dxf.modelspace().add_line((0, 0), (7, 1))
            if kind == "insert":
                block = dxf.blocks.new(name="piece")
                block.add_circle((0, 0), 1)
                dxf.modelspace().add_blockref("piece", (10, 10))
            if kind == "paper":
                dxf.paperspace().add_circle((8, 9), 1)
            dxf.saveas(path)
            with self.subTest(kind=kind), self.assertRaises(WorkbenchError):
                self.load(path)
            self.assertEqual(self.c.guard(), guard)
            self.assertIs(self.c.document.drawing, drawing)
        with patch.object(origin, "MAX_BYTES", 15):
            self.code("R12_SOURCE_INDEX_UNAVAILABLE", self.load)
        with patch.object(origin, "MAX_ROWS", 6):
            self.code("R12_SOURCE_INDEX_UNAVAILABLE", self.load)
        # A parser that lost a root may not shift the remaining records forward.
        checks = storage._dxf_checks
        with patch.object(storage, "_dxf_checks", side_effect=lambda *a: iter(list(checks(*a))[1:])):
            self.code("R12_SOURCE_INDEX_UNAVAILABLE", self.load)
        self.assertIs(self.c.document.drawing, drawing)

    def test_invalid_and_stale_queries_never_change_a_guard_or_selection(self):
        self.load()
        ids = [e.id for e in self.c.document.drawing.entities]
        self.c.select_entities([ids[3]])
        guard, drawing, h = self.c.guard(), self.c.document.drawing, self.header()
        for ordinals in ([True], [], [0], [-1], ["3"], [1, 1], [8], list(range(1, 34)), (2,)):
            with self.subTest(ordinals=ordinals):
                self.code("INVALID_ARGUMENT", lambda: self.query(ordinals))
        self.code("INVALID_ARGUMENT", lambda: self.c.inspect_r12_source_index(ordinals=[3], **guard))
        self.assertEqual(self.query([3, 4])[0]["current_id"], ids[2])
        self.assertIs(self.c.document.drawing, drawing)
        self.assertEqual((self.c.guard(), self.c.document.selection), (guard, (ids[3],)))
        self.c.move_entities([ids[2]], (1, 0), **guard)
        self.code("STALE_DOCUMENT", lambda: self.c.inspect_r12_source_index(**guard))
        self.assertEqual([r["status"] for r in self.query([3, 4], h)], ["modified", "unchanged"])

    def test_all_objects_gone_does_not_discard_history_or_rematch_new_geometry(self):
        self.load()
        doc = self.c.document
        rows = self.query([1, 2, 3, 4])
        doc.edit(replace(doc.drawing, entities=()))
        self.assertEqual(doc.drawing.sources[0].entity_ids, ())
        self.c.create_line((0, 0), (5, 0), **self.c.guard())
        out = self.root / "removed.cad.json"
        self.c.save_project_as(out, **self.c.guard())
        self.c.open_project(out, **self.c.guard())
        actual = self.query([1, 2, 3, 4])
        self.assertEqual([r["status"] for r in actual], ["missing"] * 4)
        self.assertEqual([r["original_id"] for r in actual], [r["original_id"] for r in rows])
        self.assertFalse(any(r["current_id"] for r in actual))

    def test_archive_rejects_corruption_and_logically_impossible_resealed_index(self):
        self.load()
        out = self.root / "source.cad.json"
        self.c.save_project_as(out, **self.c.guard())
        data = json.loads(out.read_bytes())
        for kind in ("stale_digest", "duplicate_id", "reordered", "invalid_ordinal", "missing_member",
                     "invalid_unit", "invalid_base", "downgrade", "extra_field"):
            item = deepcopy(data)
            evidence = item["r12_source_index"]
            rows = evidence["entries"]
            if kind == "stale_digest":
                rows[0]["geometry_sha256"] = "0" * 64
            elif kind == "duplicate_id":
                rows[1]["original_id"] = rows[0]["original_id"]
            elif kind == "reordered":
                rows[0]["original_id"], rows[1]["original_id"] = rows[1]["original_id"], rows[0]["original_id"]
            elif kind == "invalid_ordinal":
                rows[0]["ordinal"] = True
            elif kind == "missing_member":
                item["sources"][0]["entity_ids"].pop()
            elif kind == "invalid_unit":
                item["sources"][0]["source_unit"] = "cm"
            elif kind == "invalid_base":
                item["design_schema_version"] = 1
            elif kind == "downgrade":
                item["schema_version"] = 4
            elif kind == "extra_field":
                rows[0]["unexpected"] = 42
            if kind not in ("stale_digest",):
                evidence["index_sha256"] = origin._digest({k: v for k, v in evidence.items() if k != "index_sha256"})
            out.write_text(json.dumps(item))
            with self.subTest(kind=kind):
                self.code("INVALID_FILE", lambda: storage.read_project(out))

    def test_raw_missing_or_older_version_and_broken_native_records_have_no_index(self):
        raw = self.path.read_bytes()
        for a, b in ((b"AC1009", b"AC1006"), (b"$ACADVER", b"$NOT_VER"),
                     (b"SEQEND", b"LINE"), (b"VERTEX", b"UNKNOWN")):
            with self.subTest(a=a, b=b):
                self.assertIn(a, raw)
                self.code("R12_SOURCE_INDEX_UNAVAILABLE", lambda: origin.native_inventory(raw.replace(a, b)))

    @unittest.skipUnless(hasattr(Commands, "confirm_project_rectangle_contour_plan"), "Requires S21 rectangle plans")
    def test_index_coexists_with_saved_rectangle_declaration_without_changing_its_model(self):
        from engraving import cam
        from test_s13_machining_setup import declare

        path = self.root / "box.dxf"
        dxf = ezdxf.new("R12")
        corners = [(2, 2), (42, 2), (42, 27), (2, 27)]
        for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
            dxf.modelspace().add_line(a, b)
        dxf.saveas(path)
        self.load(path)
        source = self.header()
        rows = self.query([1, 2, 3, 4])
        spec = dict(mode="closed_profile", compensation="outside", direction="counterclockwise",
                    tool_diameter_mm=3.75, depth_mm=2.375, max_stepdown_mm=.875, safety_z_mm=4.125,
                    stock_bounds_mm=[-70., -48., 70., 72.], work_origin_mm=[0., 0.])
        args = {"spec": spec, "setup": declare(cam.parameters(spec), "example"),
                "edges": [{"entity_id": r["current_id"], "reverse": False} for r in rows], "intent": "profile"}
        trial = self.c.preview_rectangle_contour_toolpath(**args, **self.c.guard())
        plan = self.c.confirm_project_rectangle_contour_plan(**args, **self.c.guard(), name="declared",
                                                             model_hash=trial["model_hash"], confirmed=True)
        archive = self.root / "box.cad.json"
        self.c.save_project_as(archive, **self.c.guard())
        data = json.loads(archive.read_bytes())
        self.assertEqual((data["schema_version"], data["design_schema_version"]), (22, 21))
        self.assertEqual(data["rectangle_contour_plan"], plan["plan"])
        self.c.open_project(archive, **self.c.guard())
        self.assertEqual(self.query([1, 2, 3, 4], source), rows)
        actual = self.c.preview_rectangle_contour_toolpath(**args, **self.c.guard())
        self.assertEqual(actual["steps"], trial["steps"])

    def test_registered_mcp_can_read_order_without_auto_selection(self):
        from engraving.mcp_bridge import make_server

        async def check():
            def invoke(ws, name, args):
                return {"ok": True, "result": self.c.call_local(name, args, ws)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke):
                server = make_server(self.root)
                await server.call_tool("import_dxf", {"path": self.path.name, "source_unit": "mm",
                                                      "track_r12_source_ordinals": True, **self.c.guard()})
                result = (await server.call_tool("inspect_r12_source_index", self.c.guard())).structured_content["result"]
                args = {k: result[k] for k in ("source_id", "source_sha256")}
                args.update(ordinals=[7, 3, 4], **self.c.guard())
                reply = (await server.call_tool("inspect_r12_source_index", args)).structured_content["result"]
                self.assertEqual(reply["rows"], self.query([7, 3, 4]))
                self.assertEqual(self.c.document.selection, ())
                if hasattr(self.c, "set_contour_roles"):
                    self.assertEqual(self.c.document.drawing.contour_roles, ())
                self.assertEqual(self.c.document.drawing.cam_operations, ())
        asyncio.run(check())
