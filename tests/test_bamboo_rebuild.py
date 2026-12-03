import asyncio
from dataclasses import replace
import io
from pathlib import Path
from runpy import run_path
import tempfile
import unittest

import ezdxf

from fixture_support import BAMBOO_DXF, require_local_fixtures
from engraving.commands import Commands
from engraving.storage import save_project


APP = Path(__file__).resolve().parents[1]
SOURCE = BAMBOO_DXF
SCRIPT = run_path(str(APP / "scripts" / "rebuild_bamboo_left.py"))
STEM = SCRIPT["STEM"]


class BambooRebuildTests(unittest.TestCase):
    def set_up_case(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        case = Path(folder.name)
        (case / "evidence").mkdir()
        (case / "checkpoints").mkdir()
        return case

    def measured_drawing(self, case):
        SCRIPT["measure"](SOURCE, case)
        manifest, checksum = SCRIPT["load_measurements"](case)
        commands = Commands()
        commands.create_layer("Defpoints", 7, **commands.guard())
        for row in manifest["drawing_order"]:
            guard = commands.guard()
            if row["type"] == "POLYLINE":
                commands.create_polyline(row["vertices"], row["closed"], **guard)
            else:
                commands.create_circle(row["center"], row["radius"], **guard)
        return manifest, checksum, commands

    def test_client_is_not_called_when_launched_worker_has_no_ready_signal(self):
        case = self.set_up_case()

        class ExitingWorker:
            stdout = io.BytesIO()

            def poll(self):
                return None

        class ForeignWindowClient:
            async def call_tool(self, *_):
                raise AssertionError("A request was sent before the launched worker confirmed readiness")

        with self.assertRaisesRegex(RuntimeError, "就绪"):
            asyncio.run(SCRIPT["replay_in_session"](case, ForeignWindowClient(), ExitingWorker(), {}, "", 1, "test"))

    def test_finish_refuses_an_existing_project_with_different_object_ids(self):
        require_local_fixtures(self, SOURCE)
        case = self.set_up_case()
        manifest, checksum, commands = self.measured_drawing(case)
        accepted = commands.document.drawing
        checkpoint = case / "checkpoints" / "316-test.cad.json"
        save_project(accepted, checkpoint)
        SCRIPT["publish_json"](case / "checkpoints" / "verified.json", {
            "measurements_sha256": checksum, "file": checkpoint.name, "count": 316,
            "sha256": SCRIPT["digest"](checkpoint)})
        old = (replace(accepted.entities[0], id="older-copy"), *accepted.entities[1:])
        save_project(replace(accepted, entities=old), case / f"{STEM}.cad.json")

        async def unintended_call(*_, **__):
            self.fail("The older project was accepted")

        with self.assertRaisesRegex(RuntimeError, "对象 ID"):
            asyncio.run(SCRIPT["finish_drawing"](case, unintended_call,
                                               {"document_id": "worker", "revision": 316}, manifest, "test"))

    def test_dxf_with_matching_geometry_but_non_r12_version_fails_delivery(self):
        require_local_fixtures(self, SOURCE)
        case = self.set_up_case()
        _, _, commands = self.measured_drawing(case)
        commands.save_project_as(case / f"{STEM}.cad.json", **commands.guard())
        file = case / f"{STEM}.dxf"
        commands.export_dxf(file, **commands.guard())
        drawing = ezdxf.readfile(file)
        drawing.dxfversion = "AC1015"
        drawing.saveas(file)
        with self.assertRaisesRegex(RuntimeError, "逐对象比较失败"):
            SCRIPT["verify"](SOURCE, case)
