"""S03: independent legacy and synthetic project round trips, no private inputs."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import DrawingGroup, WorkbenchError
from engraving.geometry import Line, Polyline
from engraving.storage import read_project, save_project
from test_jdp_preflight import drawing as jdp_fixture, line_record


def legacy(version):
    payload = {
        "schema_version": version,
        "units": "mm",
        "layers": [{"name": "0", "color": 7}, {"name": "刻线", "color": 4}],
        "entities": [
            {"id": "edge-a", "type": "LINE", "layer": "0", "color": 256, "start": [-9, 13], "end": [4, 13]},
            {"id": "edge-b", "type": "LINE", "layer": "0", "color": 3, "start": [4, 13], "end": [16, 13]},
            {"id": "detail", "type": "CIRCLE", "layer": "刻线", "color": 6, "center": [10, 15], "radius": 2},
        ],
    }
    if version >= 2:
        for layer in payload["layers"]:
            locked = layer["name"] != "0"
            layer.update(off=locked, frozen=locked, locked=locked)
    if version >= 3:
        payload["cam_operations"] = [{
            "id": "old-cut", "request_id": "old-request", "plan_hash": "a" * 64,
            "source_hash": "b" * 64, "entity_ids": ["historically-removed"],
            "parameters": dict(mode="on_line", tool_diameter_mm=1, depth_mm=1, max_stepdown_mm=1,
                               safety_z_mm=5, stock_bounds_mm=[-20,-20,30,30]),
        }]
    return payload


def metadata():
    # Stored geometry is already in canonical mm, intentionally distinct from
    # what applying the saved source-to-project transform again would produce.
    return legacy(4) | {
        "groups": [
            {"id":"outer","name":"外层","parent_id":None,"entity_ids":["edge-a"]},
            {"id":"child","name":"内层","parent_id":"outer","entity_ids":["edge-b","detail"]},
        ],
        "sources": [{
            "id":"intake-1","kind":"synthetic","source_unit":"cm","unit_basis":"explicit",
            "to_project_mm":[0,-10,21,10,0,-6],"entity_ids":["edge-a","edge-b","detail"],
        }],
    }


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class ProjectMetadataTests(unittest.TestCase):
    def test_existing_file_versions_keep_ids_flags_and_historical_operation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for version in (1,2,3):
                with self.subTest(version=version):
                    path = root / f"legacy{version}.cad.json"
                    write(path, legacy(version))
                    original = path.read_bytes()
                    d = read_project(path)
                    self.assertEqual([e.id for e in d.entities], ["edge-a","edge-b","detail"])
                    self.assertEqual(d.entities[0].geometry, Line((-9,13),(4,13)))
                    self.assertEqual(d.groups+d.sources, ())
                    self.assertEqual((d.layers[1].off,d.layers[1].frozen,d.layers[1].locked), (version>1,)*3)
                    self.assertEqual(len(d.cam_operations), int(version==3))
                    if version==3:
                        self.assertEqual(d.cam_operations[0].entity_ids, ("historically-removed",))
                    target = root / f"saved{version}.cad.json"
                    save_project(d,target)
                    self.assertEqual(json.loads(target.read_bytes())["schema_version"], max(2,version))
                    self.assertEqual(read_project(target),d)
                    self.assertEqual(path.read_bytes(),original)

    def test_v4_open_and_resave_keeps_coordinates_groups_and_old_cam_refs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source, target = root/"a.cad.json",root/"b.cad.json"
            raw = metadata()
            write(source,raw)
            original = source.read_bytes()
            c = Commands()
            c.call_local("open_project", {"path":source.name,**c.guard()},root)
            before = c.document.drawing
            s, = before.sources
            self.assertEqual(s.to_project_mm,(0,-10,21,10,0,-6))
            self.assertEqual(s.entity_ids,("edge-a","edge-b","detail"))
            self.assertEqual(before.groups[1],DrawingGroup("child","内层",("edge-b","detail"),"outer"))
            self.assertEqual(before.entities[0].geometry,Line((-9,13),(4,13)))
            self.assertFalse(before.layers[1].visible)
            c.call_local("save_project_as",{"path":target.name,**c.guard()},root)
            reloaded = json.loads(target.read_bytes())
            for field in ("schema_version","units","groups","sources","layers","entities"):
                self.assertEqual(reloaded[field],raw[field],field)
            self.assertEqual(source.read_bytes(),original)
            self.assertEqual(read_project(target),before)
            c.call_local("open_project",{"path":target.name,**c.guard()},root)
            self.assertEqual(c.document.drawing,before)
            self.assertEqual(c.document.drawing.cam_operations[0].entity_ids,("historically-removed",))
            self.assertTrue(c.cam_list(c.document.id)["operations"][0]["stale"])

    def test_move_join_undo_redo_keep_metadata_and_prune_only_removed_members(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"work.cad.json"
            write(path, metadata())
            c = Commands()
            c.open_project(path,**c.guard())
            before = c.document.drawing
            c.move_entities(["edge-a"], [1,2], **c.guard())
            self.assertEqual(c.document.drawing.sources,before.sources)
            self.assertEqual(c.document.drawing.groups,before.groups)
            c.undo(**c.guard())
            self.assertEqual(c.document.drawing,before)
            c.join_contours(["edge-a","edge-b"],**c.guard())
            joined = c.document.drawing
            self.assertEqual([e.id for e in joined.entities],["edge-a","detail"])
            self.assertEqual(joined.groups[1].id,"child")
            self.assertEqual(joined.groups[1].entity_ids,("detail",))
            self.assertEqual(joined.sources[0].entity_ids,("edge-a","detail"))
            self.assertEqual(joined.sources[0].to_project_mm,before.sources[0].to_project_mm)
            self.assertEqual(joined.cam_operations,before.cam_operations)
            c.undo(**c.guard())
            self.assertEqual(c.document.drawing,before)
            c.redo(**c.guard())
            self.assertEqual(c.document.drawing,joined)

    def test_dxf_header_and_explicit_inches_record_already_applied_scale(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for version, basis in (("R2010","header"),("R12","explicit")):
                with self.subTest(version=version):
                    source, target = root/f"{version}.dxf",root/f"{version}.cad.json"
                    dx = ezdxf.new(version)
                    if basis=="header":
                        dx.units = ezdxf.units.IN
                    dx.modelspace().add_line((1,-2), (3,-2))
                    dx.saveas(source)
                    original = source.read_bytes()
                    c = Commands()
                    c.import_dxf(source,source_unit="in" if basis=="explicit" else None,**c.guard())
                    e, = c.document.drawing.entities
                    s, = c.document.drawing.sources
                    self.assertEqual((s.kind,s.source_unit,s.unit_basis,s.entity_ids),
                                     ("dxf","in",basis,(e.id,)))
                    # Independently bound the nominal conversion, and require
                    # the record to preserve the exact binary value actually applied.
                    factor = s.to_project_mm[0]
                    self.assertAlmostEqual(factor,25.4,delta=2e-9)
                    self.assertEqual(factor,s.to_project_mm[4])
                    self.assertEqual(e.geometry.start,(factor,-2*factor))
                    self.assertEqual(e.geometry.end,(3*factor,-2*factor))
                    c.save_project_as(target,**c.guard())
                    self.assertNotIn(str(root),target.read_text(encoding="utf-8"))
                    self.assertNotIn(source.name,target.read_text(encoding="utf-8"))
                    self.assertEqual(read_project(target),c.document.drawing)
                    self.assertEqual(source.read_bytes(),original)

    def test_framed_jdp_records_known_format_and_uses_identity(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root/"synthetic.jdp"
            source.write_bytes(jdp_fixture([("刻线",[(1,line_record(11))])])[0])
            c = Commands()
            c.import_jdp(source,**c.guard())
            e, = c.document.drawing.entities
            s, = c.document.drawing.sources
            self.assertEqual(s.unit_basis,"known_format")
            self.assertEqual((s.kind,s.source_unit,s.entity_ids),("jdp","mm",(e.id,)))
            self.assertEqual(s.to_project_mm,(1,0,0,0,1,0))
            self.assertIsInstance(e.geometry,Polyline)
            self.assertFalse(e.geometry.closed)
            self.assertEqual([(v.xy,v.bulge) for v in e.geometry.vertices],[((11,0),0),((14,4),0)])
            target = root/"independent.cad.json"
            save_project(c.document.drawing,target)
            self.assertEqual(read_project(target),c.document.drawing)

    def test_malformed_v4_metadata_does_not_load(self):
        cases = [
            ("cycle", lambda d: d["groups"][0].update(parent_id="child")),
            ("unknown parent", lambda d: d["groups"][0].update(parent_id="missing")),
            ("unknown member", lambda d: d["groups"][0].update(entity_ids=["unknown"])),
            ("duplicate member", lambda d: d["groups"][0].update(entity_ids=["detail"])),
            ("duplicate group", lambda d: d["groups"].append(deepcopy(d["groups"][0]))),
            ("duplicate origin", lambda d: d["sources"].append(deepcopy(d["sources"][0]))),
            ("bad origin member", lambda d: d["sources"][0].update(entity_ids=["unknown"])),
            ("singular transform", lambda d: d["sources"][0].update(to_project_mm=[1,2,0,2,4,1])),
            ("nonfinite transform", lambda d: d["sources"][0].update(to_project_mm=[1,0,0,0,1,float("nan")])),
            ("bool transform", lambda d: d["sources"][0].update(to_project_mm=[True,0,0,0,1,0])),
            ("basis", lambda d: d["sources"][0].update(unit_basis="guessed")),
            ("unit", lambda d: d["sources"][0].update(source_unit="unknown")),
            ("source path", lambda d: d["sources"][0].update(path="unapproved")),
            ("document extension", lambda d: d.update(extension="unrecognized")),
            ("entity extension", lambda d: d["entities"][0].update(embedded_path="unrecognized")),
            ("mislabeled metadata", lambda d: d.update(schema_version=3)),
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"broken.cad.json"
            for name, mutate in cases:
                with self.subTest(name=name):
                    d = metadata()
                    mutate(d)
                    write(path,d)
                    with self.assertRaises(WorkbenchError) as error:
                        read_project(path)
                    self.assertEqual(error.exception.code,"INVALID_FILE")
            path.write_text(json.dumps(metadata()).replace('"units": "mm"', '"units": "in", "units": "mm"'),
                            encoding="utf-8")
            with self.assertRaisesRegex(WorkbenchError,"重复字段"):
                read_project(path)

    def test_atomic_no_overwrite_and_write_failure_leave_no_target_or_temp(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source, existing, target = (root/f"{name}.cad.json" for name in ("source","existing","new"))
            write(source,metadata())
            drawing = read_project(source)
            existing.write_bytes(b"not ours")
            before = {p:p.read_bytes() for p in root.iterdir()}
            with self.assertRaises(WorkbenchError) as error:
                save_project(drawing,existing)
            self.assertEqual(error.exception.code,"OUTPUT_EXISTS")
            with patch("engraving.storage.os.fsync",side_effect=OSError("synthetic failure")):
                with self.assertRaises(WorkbenchError) as error:
                    save_project(drawing,target)
            self.assertEqual(error.exception.code,"IO_ERROR")
            invalid = replace(drawing, groups=(DrawingGroup("g","bad",("no-such-entity",)),))
            with self.assertRaises(WorkbenchError) as error:
                save_project(invalid,target)
            self.assertEqual(error.exception.code,"INVALID_PROJECT_METADATA")
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},before)
