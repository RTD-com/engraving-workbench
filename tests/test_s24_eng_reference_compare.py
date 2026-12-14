"""Independently authored public ENG bytes and real saved-path comparison."""

import asyncio
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from math import nextafter
import os
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_reference_compare, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s20_relief_process import grid_at
from test_s22_planar_playback import BASE, configured
from test_s22_relief_playback import save as save_relief


PATH = "reference/synthetic.eng"


def archive(blocks):
    """Build fictitious records independently, without the product reader."""
    table = 96
    frame = 268
    data = bytearray(frame + 64)
    data[:8] = b"JDP-ENG\0"
    pack_into("<H2xII", data, 20, 0x0501, table, frame)
    pack_into("<HH", data, table, 2, 0x0102)
    for i, (name, diameter) in enumerate(((b"shop-a", 2.), (b"shop-b", 3.5))):
        at = table + 4 + i * 84
        data[at:at+len(name)] = name
        pack_into("<iffff", data, at+64, 7+i, diameter, .2, .8, 120.)
    pack_into("<HHI", data, frame, 5, 8, len(data))
    blocks_at, record_offsets = [], []
    for tool, mode, xor_key, anchor, records, pad in blocks:
        block, offsets = bytearray(70), []
        parts = [pack("<B" + "f"*len(args), op, *args) for op, *args in records]
        payload = b"".join(parts)
        if mode == 1:
            payload = bytes(byte ^ xor_key for byte in payload)
        pack_into("<HH", block, 0, 1, tool)
        pack_into("<3f", block, 20, *anchor[:2], -anchor[2])
        pack_into("<2H", block, 54, len(parts), len(payload))
        pack_into("<3H", block, 64, mode, 0x4500 | xor_key, len(pad))
        blocks_at.append(len(data))
        at = len(data) + len(block) + len(pad)
        for raw in parts:
            offsets.append(at)
            at += len(raw)
        record_offsets.append(offsets)
        data.extend(block + pad + payload)
    return bytes(data), blocks_at, record_offsets


def pair(block, op_id, work, action_start, shift, *, record_start=0, records=2, actions=2):
    return {"block_index": block, "record_start": record_start, "record_count": records,
            "operation_id": op_id, "action_start": action_start, "action_count": actions,
            "work_frame_id": work, "alignment": "aligned_xyz_translation", "reference_to_work_mm": list(shift)}


class S24EngCompareTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / PATH
        self.file.parent.mkdir()
        self.c = Commands()

    def state(self):
        c = self.c
        return (c.get_document(), c.document.drawing, c.document.selection,
                {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*")
                 if p.is_file() and not p.is_symlink()})

    def prepare(self):
        c = self.c
        first = c.create_polyline([(5., 7., 1.), (11., 7., 0.), (15., 12.)], **c.guard())["entity_id"]
        a = configured(c, [first], BASE | {"depth_mm": 1.}, "east")
        origin = (854_312.125, -688_000.5)
        x, y = origin
        second = c.create_polyline([(x+24., y+14., -1.), (x+16., y+14., 0.), (x+12., y+19.)],
                                   **c.guard())["entity_id"]
        b = configured(c, [second], BASE | {"depth_mm": 1.25, "max_stepdown_mm": 1.25,
                                          "tool_diameter_mm": 3.5, "work_origin_mm": list(origin)}, "west")
        blocks = [
            (0, 1, 0x71, (-7., 11., -3.), ((17, -1., 11., -4., 11.), (7, 3., 16., 3.)), b"\x41"),
            (1, 1, 0x2C, (34., 11., .75), ((16, 26., 11., 30., 11.), (7, 22., 16., -.75)), b""),
            (0, 7, 0, (12., -5., 3.), ((0xB1, 9.),), b"\x47\x29"),
        ]
        raw, starts, offsets = archive(blocks)
        self.file.write_bytes(raw)
        spec = {"units": "mm", "position_tolerance_mm": 0., "angle_tolerance_deg": 0.,
                "pairs": [pair(0, a, "frame-east", 1, (12., -4., 2.)),
                          pair(1, b, "frame-west", 1, (-10., 3., -2.))]}
        return a, b, raw, starts, offsets, blocks, spec

    def report(self, spec, path=PATH, guard=None):
        return self.c.compare_eng_reference(path, spec, **(guard or self.c.guard()), workspace=self.root)

    def page(self, spec, h, path=PATH, guard=None, **options):
        return self.c.read_eng_comparison_rows(path, spec, h, **(guard or self.c.guard()),
                                               workspace=self.root, **options)

    def reject(self, code, callback, *args, **kwargs):
        before = self.state()
        with self.assertRaises(WorkbenchError) as got:
            callback(*args, **kwargs)
        self.assertEqual(got.exception.code, code)
        self.assertEqual(self.state(), before)
        return got.exception

    def test_current_two_real_source_slices_signed_geometry_tool_and_location_no_inference(self):
        c = self.c
        a, b, raw, starts, offsets, _, spec = self.prepare()
        before = self.state()
        report = self.report(spec)
        self.assertEqual(report, self.report(spec))
        self.assertEqual(report["scope"], "offline_eng_reference_comparison")
        self.assertEqual(report["scope_of_match"], "selected_position_and_true_xy_arc_evidence_only")
        self.assertEqual(report["reference_sha256"], sha256(raw).hexdigest())
        self.assertEqual(report["counts"], {"match": 4})
        self.assertEqual((report["pair_count"], report["row_count"], report["reference_block_count"]), (2, 4, 3))
        self.assertEqual(report["source_preflight_hash"], c.inspect_eng_write_preflight([a, b], **c.guard())["preflight_hash"])
        self.assertEqual(report["interblock_motion"], "not_inferred")
        for key in ("whole_file_integrity_verified", "motion_classification_verified", "physical_verified", "writes_files"):
            self.assertIs(report[key], False)
        for i, summary in enumerate(report["pairs"]):
            self.assertEqual(summary["pair_index"], i)
            self.assertEqual(summary["operation_index"], i)
            self.assertEqual(summary["block_offset"], starts[i])
            self.assertEqual(summary["block_data_offset"], offsets[i][0])
            self.assertEqual(summary["block_end_offset"], starts[i+1])
            self.assertEqual(summary["boundary_start"]["status"], "position_only")
            self.assertEqual(summary["boundary_end"]["status"], "position_only")
            self.assertEqual(summary["boundary_start"]["reference_offset"], starts[i])
            self.assertEqual(summary["boundary_end"]["reference_offset"], offsets[i][1])
            self.assertTrue(summary["boundary_start"]["check"]["within_tolerance"])
            self.assertEqual(summary["boundary_end"]["check"]["delta_mm"], [0., 0., 0.])
            self.assertEqual(summary["tool"]["reference"]["index"], i)
            self.assertEqual(summary["tool"]["checks"]["diameter_mm"]["delta"], 0.)
            self.assertFalse(summary["tool"]["identity_or_tool_change_verified"])
            self.assertNotIn("tip_diameter_mm", summary["tool"]["checks"])
        left = self.page(spec, report["comparison_hash"], limit=3)
        right = self.page(spec, report["comparison_hash"], offset=left["next_offset"], limit=3)
        rows = left["rows"] + right["rows"]
        self.assertIsNone(right["next_offset"])
        self.assertEqual([row["reference"]["offset"] for row in rows], offsets[0] + offsets[1])
        self.assertEqual([row["action_index"] for row in rows], [1, 2, 1, 2])
        self.assertEqual([row["record_index"] for row in rows], [0, 1, 0, 1])
        for row in rows:
            key = a if row["pair_index"] == 0 else b
            model = c.inspect_toolpath_model([key], **c.guard())
            source = c.read_toolpath_model_steps([key], key, model["model_hash"], **c.guard(),
                                                 offset=row["action_index"], limit=1)["steps"][0]
            self.assertEqual(source, row["plan"])
            self.assertEqual(row["motion_classification"], "not_verified")
            self.assertTrue(all(check["within_tolerance"] for check in row["checks"].values()))
        self.assertEqual([row["reference"]["sweep_deg"] for row in rows if row["reference"]["kind"] == "arc"], [180., -180.])
        self.assertEqual(self.state(), before)

    def test_ordinal_differences_repeat_lengths_and_exact_represented_position_tolerance(self):
        _, _, raw, _, _, blocks, spec = self.prepare()
        # An inserted repeat is neither elided nor moved to the nearest
        # position: it consumes ordinal row 1, and the final row is unmatched.
        old_b = blocks[1]
        x, y, z = (26., 11., .75)
        middle = (7, x, y, -z)
        blocks[1] = (*old_b[:4], (old_b[4][0], middle, old_b[4][1]), old_b[5])
        self.file.write_bytes(archive(blocks)[0])
        spec["pairs"][1]["record_count"] = 3
        report = self.report(spec)
        page = self.page(spec, report["comparison_hash"], offset=2)
        self.assertEqual([row["status"] for row in page["rows"]], ["match", "difference", "reference_only"])
        self.assertTrue(page["rows"][1]["reference"]["repeated_position"])
        self.assertEqual(page["rows"][1]["reference"]["start_xyz_mm"], page["rows"][1]["reference"]["xyz_mm"])
        self.assertFalse(page["rows"][1]["checks"]["repeated_position"]["within_tolerance"])
        self.assertIsNone(page["rows"][2]["plan"])
        self.assertEqual(report["pairs"][1]["boundary_end"]["status"], "not_comparable")

        self.file.write_bytes(raw)
        spec["pairs"][1]["record_count"] = 1
        brief = self.report(spec)
        tail = self.page(spec, brief["comparison_hash"], offset=2)["rows"]
        self.assertEqual([row["status"] for row in tail], ["match", "plan_only"])
        self.assertIsNone(tail[-1]["reference"])

        # Flip just the numeric ARC opcode, keeping identical endpoints and
        # center. Opposite sign cannot be excused by numeric tolerance.
        first = blocks[0]
        blocks[0] = (*first[:4], ((16, *first[4][0][1:]), first[4][1]), first[5])
        blocks[1] = old_b
        self.file.write_bytes(archive(blocks)[0])
        spec["pairs"][1]["record_count"] = 2
        spec["angle_tolerance_deg"] = 5.
        report = self.report(spec)
        changed = self.page(spec, report["comparison_hash"], limit=1)["rows"][0]
        self.assertEqual(changed["status"], "difference")
        self.assertTrue(changed["checks"]["end"]["within_tolerance"])
        self.assertTrue(changed["checks"]["arc_center"]["within_tolerance"])
        self.assertFalse(changed["checks"]["arc_direction"]["within_tolerance"])

        self.file.write_bytes(raw)
        spec["pairs"][0]["reference_to_work_mm"][0] += .125
        spec["position_tolerance_mm"] = .125
        at_limit = self.report(spec)
        self.assertEqual(at_limit["counts"], {"match": 4})
        spec["position_tolerance_mm"] = nextafter(.125, 0.)
        over = self.report(spec)
        self.assertEqual(over["counts"], {"difference": 2, "match": 2})
        row = self.page(spec, over["comparison_hash"], limit=1)["rows"][0]
        self.assertEqual(row["checks"]["start"]["delta_mm"], [.125, 0., 0.])
        self.assertFalse(row["checks"]["start"]["within_tolerance"])

    def test_mapped_real_saved_relief_variable_z_and_explicit_event_remain_distinct(self):
        c = self.c
        a, _, _, _, _, _, spec = self.prepare()
        relief = save_relief(c, grid_at())
        snap = c._read_saved_relief_snapshot(relief, **c.guard())
        frame = snap.preview.source.parameters["frame"]["frame_id"]
        i, action = next((i, s.line) for i, s in enumerate(snap.steps)
                         if s.line.motion == "cut" and s.line.start_mm[2] != s.line.end_mm[2])
        x, y, z = action.end_mm
        data = archive([(0, 1, 0x68, action.start_mm, [(7, x, y, -z)], b"")])[0]
        self.file.write_bytes(data)
        req = spec | {"position_tolerance_mm": .00001,
                      "pairs": [pair(0, relief, frame, i, (0, 0, 0), records=1, actions=1)]}
        report = self.report(req)
        self.assertEqual(report["counts"], {"match": 1})
        step = self.page(req, report["comparison_hash"])["rows"][0]
        self.assertEqual(step["plan"], snap.page(i, 1)["steps"][0])
        self.assertNotEqual(step["plan"]["start_mm"][2], step["plan"]["end_mm"][2])
        self.assertEqual(step["motion_classification"], "not_verified")

        s14, ctx = c._offline_toolpath_model([a], **c.guard())
        op, = s14.operations
        event = toolpath_model.AuxiliaryEvent("pause", op.steps[0].start)
        changed = toolpath_model.Toolpath((replace(op, steps=(event, *op.steps)),))
        req = spec | {"pairs": [spec["pairs"][0] | {"action_start": 0, "action_count": 1, "record_count": 1}]}
        with patch.object(c, "_offline_toolpath_model", return_value=(changed, ctx)):
            result = self.report(req)
            row = self.page(req, result["comparison_hash"])["rows"][0]
            self.assertEqual(row["status"], "not_comparable")
            self.assertEqual(row["checks"]["reason"], "reference_motion_record_does_not_identify_events")
            self.assertEqual(row["plan"], {"index": 0, **event.as_dict()})
            self.assertEqual(result["pairs"][0]["boundary_start"]["status"], "not_comparable")

    def test_full_selected_block_and_all_sources_checked_not_partial_prefix(self):
        a, b, raw, _, offsets, blocks, spec = self.prepare()
        report = self.report(spec)
        h = report["comparison_hash"]
        # Tail outside explicitly selected records still belongs to a selected
        # block and may not be skipped even for a page belonging to block 0.
        alt = blocks[1]
        blocks[1] = (*alt[:4], (*alt[4], (0xE1, 1.)), alt[5])
        blob, _, where = archive(blocks)
        self.file.write_bytes(blob)
        bad = self.reject("UNSUPPORTED_ENG_ENCODING", self.page, spec, h, limit=1)
        self.assertIn(f"0x{where[1][-1]:X}", str(bad))
        self.file.write_bytes(raw[:offsets[1][-1]+2])
        self.reject("INVALID_ENG", self.report, spec)
        self.file.write_bytes(raw)
        h = self.report(spec)["comparison_hash"]
        invalid_frames = deepcopy(spec)
        invalid_frames["pairs"][1]["work_frame_id"] = "frame-east"
        self.reject("ENG_COMPARE_FRAME_MISMATCH", self.report, invalid_frames)
        with patch("engraving.eng_reference_compare.MAX_DECODED_RECORDS", 3):
            self.reject("ENG_COMPARE_LIMIT", self.report, spec)
        with patch("engraving.eng_reference_compare.MAX_FILE_BYTES", len(raw)-1):
            self.reject("ENG_COMPARE_LIMIT", self.report, spec)
        with patch("engraving.eng_reference_compare.MAX_ROWS_BYTES", 1):
            self.reject("ENG_COMPARE_LIMIT", self.report, spec)
        malformed_maps = (
            spec | {"pairs": [*reversed(spec["pairs"])]},
            spec | {"pairs": [spec["pairs"][0], spec["pairs"][0]]},
            spec | {"pairs": [spec["pairs"][0] | {"record_start": True}]},
            spec | {"pairs": [spec["pairs"][0] | {"alignment": "reflect_z"}]},
            spec | {"pairs": [spec["pairs"][0] | {"reference_to_work_mm": [0, 0]}]},
            spec | {"position_tolerance_mm": 1.00000001}, spec | {"angle_tolerance_deg": float("nan")},
            spec | {"units": "in"}, spec | {"pairs": []}, spec | {"assume_verified": True},
        )
        for bad in malformed_maps:
            self.reject("INVALID_ENG_COMPARE_SPEC", self.report, bad)
        for update in ({"action_start": 10}, {"record_count": 100}, {"block_index": 3}):
            self.reject("INVALID_ENG_COMPARE_RANGE", self.report, spec | {"pairs": [spec["pairs"][0] | update]})
        reordered = (spec["pairs"][0] | {"operation_id": b, "work_frame_id": "frame-west"},
                     spec["pairs"][1] | {"operation_id": a, "work_frame_id": "frame-east"})
        self.reject("INVALID_ENG_COMPARE_RANGE", self.report, spec | {"pairs": list(reordered)})
        self.reject("INVALID_ARGUMENT", self.page, spec, h, offset=5)
        self.reject("INVALID_ARGUMENT", self.page, spec, h, limit=False)
        self.reject("INVALID_ARGUMENT", self.page, spec, "12")
        self.reject("PREVIEW_MISMATCH", self.page, spec | {"position_tolerance_mm": .001}, h)
        c = self.c
        previous = c.guard()
        c.cam_set_enabled(b, False, **previous)
        self.reject("STALE_DOCUMENT", self.page, spec, h, guard=previous)
        stopped = self.reject("DISABLED_OPERATION", self.page, spec, h, limit=1)
        self.assertEqual(stopped.location.operation_id, b)

    def test_workspace_bound_regular_read_identity_retains_all_bytes_and_checks_live_name(self):
        _, _, raw, _, offsets, _, spec = self.prepare()
        result = self.report(spec)
        h = result["comparison_hash"]
        saved = self.file.stat()
        with patch("engraving.eng_reference_compare._state", return_value=(4, 5, len(raw), 6, 7)):
            anchored = self.report(spec)
            blob = bytearray(raw)
            blob[offsets[-1][0]] ^= 8  # Valid opaque bytes in an unselected block.
            self.file.write_bytes(blob)
            self.reject("PREVIEW_MISMATCH", self.page, spec, anchored["comparison_hash"])
            self.assertNotEqual(self.report(spec)["reference_sha256"], anchored["reference_sha256"])
        replacement = self.file.with_name("replacement.eng")
        replacement.write_bytes(raw)
        os.utime(replacement, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        replacement.replace(self.file)
        self.reject("PREVIEW_MISMATCH", self.page, spec, h)
        after = self.report(spec)
        self.assertEqual(after["reference_sha256"], result["reference_sha256"])
        self.assertNotEqual(after["comparison_hash"], h)

        # Exercise a changed live name while the descriptor still names the
        # original. Windows may refuse an actual rename with the read handle
        # open. Keep the real handle and normal guard, but model the second
        # path observation using a distinct, same-byte file's real metadata.
        replacement.write_bytes(raw)
        os.utime(replacement, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        other_name = replacement.lstat()
        self.assertNotEqual(eng_reference_compare._state(other_name),
                            eng_reference_compare._state(self.file.lstat()))
        real_path_guard = eng_reference_compare._unguarded_paths
        real_fdopen = os.fdopen
        opened = []
        with ExitStack() as fixture:
            def track_stream(*args, **kwargs):
                stream = real_fdopen(*args, **kwargs)
                fixture.callback(stream.close)
                opened.append(stream)
                return stream

            def observe_name(*args):
                original = real_path_guard(*args)
                if not opened:
                    return original
                self.assertEqual(len(opened), 1)
                self.assertFalse(opened[0].closed)
                return other_name

            with (patch.object(eng_reference_compare, "_unguarded_paths", side_effect=observe_name) as observed,
                  patch.object(os, "fdopen", side_effect=track_stream)):
                self.reject("ENG_REFERENCE_CHANGED", self.report, spec)
            self.assertEqual(observed.call_count, 2)
            self.assertEqual(len(opened), 1)
            self.assertTrue(opened[0].closed)
        self.assertEqual(self.file.read_bytes(), raw)

        for name in (str(self.file), "../outside.eng", "C:/outside.eng", "reference/synthetic.eng:stream", "NUL"):
            self.reject("PATH_OUTSIDE_WORKSPACE", self.report, spec, name)
        self.reject("INVALID_ENG_REFERENCE_FILE", self.report, spec, "reference")
        if hasattr(os, "mkfifo"):
            fifo = self.file.with_name("not-regular.eng")
            os.mkfifo(fifo)
            try:
                with self.assertRaises(WorkbenchError) as error:
                    self.report(spec, fifo.relative_to(self.root))
                self.assertEqual(error.exception.code, "INVALID_ENG_REFERENCE_FILE")
            finally:
                fifo.unlink()
        with TemporaryDirectory() as tmp:
            external = Path(tmp) / "not-in-workspace.eng"
            external.write_bytes(raw)
            alias = self.file.with_name("link.eng")
            try:
                alias.symlink_to(external)
            except OSError:
                pass  # Some Windows configurations disallow creating symlinks.
            else:
                self.reject("INVALID_ENG_REFERENCE_FILE", self.report, spec, alias.relative_to(self.root))
            self.assertEqual(external.read_bytes(), raw)

    def test_stream_creation_failure_closes_the_untransferred_reference_descriptor(self):
        _, _, raw, _, _, _, spec = self.prepare()
        real_open, real_close = eng_reference_compare._opened, os.close
        reference_fds, closed = [], []
        with ExitStack() as fixture:
            def track_open(*args):
                fd = real_open(*args)
                reference_fds.append(fd)
                # Keep the test self-cleaning even if the production close regresses.
                fixture.callback(lambda: real_close(fd) if fd not in closed else None)
                return fd

            def track_close(fd):
                real_close(fd)
                closed.append(fd)

            with (patch.object(eng_reference_compare, "_opened", side_effect=track_open),
                  patch.object(os, "fdopen", side_effect=OSError("synthetic stream creation failure")) as stream,
                  patch.object(os, "close", side_effect=track_close)):
                self.reject("ENG_REFERENCE_READ_FAILED", self.report, spec)
            fd, = reference_fds
            stream.assert_called_once_with(fd, "rb")
            self.assertEqual(closed.count(fd), 1)
        self.assertEqual(self.report(spec)["reference_sha256"], sha256(raw).hexdigest())

    def test_portable_paths_refuse_alias_syntax_before_stat_or_open(self):
        _, _, raw, _, _, _, spec = self.prepare()
        rejected = (
            "reference/synthetic.eng:notes", "reference:ads/file.eng",
            "reference/synthetic.eng.", "reference/synthetic.eng ",
            "reference./synthetic.eng", "reference /synthetic.eng", "reference/ synthetic.eng",
            "reference/CoN.ENG", "AUX.txt/synthetic.eng", "reference/LPT1.txt", "reference/COM¹.eng",
            "reference/./synthetic.eng", "reference//synthetic.eng", "./reference/synthetic.eng",
            "reference/synthetic.eng/", "reference/../synthetic.eng",
            "reference\\synthetic.eng", r"\\server\share\file.eng", "C:relative.eng",
            "reference/control\tfile.eng", 'reference/x"y.eng', "reference/?.eng", "reference/" + "x"*241,
        )
        with (patch("engraving.eng_reference_compare._unguarded_paths",
                    side_effect=AssertionError("alias reached the filesystem")) as path,
              patch("engraving.eng_reference_compare._opened",
                    side_effect=AssertionError("alias was opened")) as opened):
            for name in rejected:
                with self.subTest(name=name):
                    self.reject("PATH_OUTSIDE_WORKSPACE", self.report, spec, name)
            path.assert_not_called()
            opened.assert_not_called()
        self.assertEqual(self.report(spec, Path(PATH))["reference_sha256"], sha256(raw).hexdigest())
        nested = self.root / "正常目录" / "参考 刀路.ENG"
        nested.parent.mkdir()
        nested.write_bytes(raw)
        self.assertEqual(self.report(spec, "正常目录/参考 刀路.ENG")["counts"], {"match": 4})
        self.assertEqual(nested.read_bytes(), raw)

    def test_windows_style_path_creation_time_and_handle_change_time_are_distinct(self):
        _, _, raw, _, _, _, spec = self.prepare()
        open_stat = os.fstat
        path_stat = eng_reference_compare._unguarded_paths
        decode = eng_reference_compare.eng_motion.decode_motion_block
        timestamps = {"path": 70, "handle": 91}

        def modeled(info, interface):
            return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino, st_mode=info.st_mode,
                                   st_size=info.st_size, st_mtime_ns=info.st_mtime_ns,
                                   st_nlink=info.st_nlink, st_birthtime_ns=70,
                                   st_ctime_ns=timestamps[interface])

        with (patch("engraving.eng_reference_compare._WINDOWS", True),
              patch("engraving.eng_reference_compare._unguarded_paths",
                    side_effect=lambda *args: modeled(path_stat(*args), "path")),
              patch("engraving.eng_reference_compare.os.fstat",
                    side_effect=lambda fd: modeled(open_stat(fd), "handle"))):
            initial = self.report(spec)
            self.assertEqual(initial["counts"], {"match": 4})
            for interface in ("handle", "path"):
                def change_late(*args):
                    timestamps[interface] += 1
                    return decode(*args)

                with patch("engraving.eng_reference_compare.eng_motion.decode_motion_block", side_effect=change_late):
                    self.reject("ENG_REFERENCE_CHANGED", self.report, spec)
                fresh = self.report(spec)
                self.assertEqual(fresh["reference_sha256"], initial["reference_sha256"])
                self.assertNotEqual(fresh["comparison_hash"], initial["comparison_hash"])
        self.assertEqual(self.file.read_bytes(), raw)

    def test_real_registered_mcp_shared_pages_strict_no_output(self):
        _, _, _, _, _, _, spec = self.prepare()
        before = self.state()
        c = self.c
        def request(ws, name, arguments):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": arguments}).encode())
        async def actual():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                args = dict(path=PATH, spec=spec, **c.guard())
                info = (await api.call_tool("compare_eng_reference", args)).structured_content["result"]
                self.assertEqual(info, self.report(spec))
                options = args | dict(comparison_hash=info["comparison_hash"], offset=1, limit=2)
                page = (await api.call_tool("read_eng_comparison_rows", options)).structured_content["result"]
                self.assertEqual(page, self.page(spec, info["comparison_hash"], offset=1, limit=2))
                schema = {tool.name: tool.input_schema for tool in await api.list_tools()}
                for name, kwargs in (("compare_eng_reference", args), ("read_eng_comparison_rows", options)):
                    self.assertFalse(schema[name]["additionalProperties"])
                    for k in ("workspace", "output_path"):
                        with self.assertRaises(ToolError):
                            await api.call_tool(name, kwargs | {k: "outside"})
                        self.assertEqual(request(self.root, name, kwargs | {k: "outside"})["error"]["code"],
                                         "INVALID_ARGUMENT")
        asyncio.run(actual())
        self.assertEqual(self.state(), before)
