"""A late edit or reopen must not publish an old v10/v12 grid playback report."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving import relief_playback
from engraving.commands import Commands
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s22_relief_playback as rect


class ReliefReportGuardTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()

    def project(self, is_l=False):
        assert not is_l, "L-boundary relief playback is deferred until the Wave-2 L-boundary batch"
        c = self.c = Commands()
        grid, settings = rect.grid_at(), rect.SAMPLE
        oid, suffix = rect.save(c, grid), ''
        target = Path(self.enterContext(TemporaryDirectory(dir=self.workspace))) / 'synthetic.cad.json'
        c.save_project_as(target, **c.guard())
        c.open_project(target, **c.guard())
        args = {'operation_id': oid, 'spec': settings, **c.guard()}
        summary = 'inspect_relief_playback' + suffix
        read = 'read_relief_playback' + suffix + '_frame'
        result = self.call(summary, args)['result']
        page_args = args | {'frame_index': 1, 'offset': 0, 'limit': 2, 'playback_hash': result['playback_hash']}
        self.assertEqual(self.call(read, page_args)['result'], getattr(c, read)(**page_args))
        return grid, target, summary, read, args, page_args

    def call(self, name, args):
        def dispatch(workspace, tool, arguments):
            call = json.dumps({'tool': tool, 'arguments': arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), call)

        async def run():
            with patch('engraving.mcp_bridge.request_tool', side_effect=dispatch):
                return (await make_server(self.workspace).call_tool(name, args)).structured_content
        return asyncio.run(run())

    def test_changed_source_datum_during_response_returns_no_old_frames_or_sample_prefix(self):
        self.exercise('datum')

    def test_same_file_same_revision_new_document_during_response_returns_no_old_payload(self):
        self.exercise('reopen')

    def exercise(self, action):
        for is_l in (False,):
            for projection in ('summary', 'page'):
                with self.subTest(l_shape=is_l, result=projection):
                    grid, target, summary, read, args, page_args = self.project(is_l)
                    c, old_doc = self.c, self.c.document
                    original = target.read_bytes()
                    method = getattr(relief_playback.PlaybackFrames, projection)
                    observed = []

                    def project_then_edit(snapshot, *params):
                        # Real projection and a real workspace change; only control their ordering.
                        report = method(snapshot, *params)
                        observed.append(report['revision'])
                        if action == 'reopen':
                            c.open_project(target, **c.guard())
                        else:
                            updated = replace(grid, z_datum_mm=grid.z_datum_mm + .5)
                            c.document.edit(replace(c.document.drawing, height_grids=(updated,)))
                        return report

                    name, request = (summary, args) if projection == 'summary' else (read, page_args)
                    with patch.object(relief_playback.PlaybackFrames, projection, project_then_edit):
                        reply = self.call(name, request)
                    self.assertEqual(observed, [args['expected_revision']])
                    self.assertFalse('result' in reply, f'{name} returned an obsolete result after {action}')
                    self.assertEqual(reply['error']['code'], 'STALE_DOCUMENT')
                    self.assertFalse({'samples', 'frames', 'frame', 'playback_hash'} & reply['error'].keys())
                    self.assertEqual(target.read_bytes(), original)
                    row = c.cam_get(c.document.id, args['operation_id'])
                    new = args | c.guard()
                    if action == 'reopen':
                        self.assertIsNot(c.document, old_doc)
                        self.assertEqual(c.document.revision, old_doc.revision)
                        self.assertFalse(row['stale'])
                        fresh = self.call(summary, new)['result']
                        self.assertNotEqual(fresh['playback_hash'], page_args['playback_hash'])
                        self.assertEqual(self.call(read, page_args | c.guard())['error']['code'], 'PREVIEW_MISMATCH')
                    else:
                        self.assertEqual(row['stale_reasons'], ['OPERATION_GRID_CHANGED'])
                        self.assertEqual(self.call(summary, new)['error']['code'], 'STALE_OPERATION')
                        c.undo(**c.guard())
                        self.assertIn('frames', self.call(summary, args | c.guard())['result'])
