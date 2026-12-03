"""Exercise the released stdio bridge against the running desktop."""

import argparse
import asyncio
from hashlib import file_digest
import json
from pathlib import Path
import sys

from mcp import Client, StdioServerParameters

from engraving.storage import read_dxf


def guard(state):
    return {"document_id": state["document_id"], "expected_revision": state["revision"]}


def sha256(path: Path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


async def check(workspace: Path, output: Path):
    launcher = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", str(workspace)],
        cwd=str(workspace),
    )
    fixture = workspace / "竹.dxf"
    source_hash = sha256(fixture)
    async with Client(launcher, mode="legacy", read_timeout_seconds=30) as client:
        async def tool(name, **arguments):
            reply = await client.call_tool(name, arguments)
            response = reply.structured_content
            if response is None or not response["ok"]:
                raise RuntimeError(f"{name}: {response or reply.content}")
            return response["result"]

        current = await tool("get_document")
        if current["dirty"]:
            raise RuntimeError("当前工作台有未保存修改。")
        output.mkdir(parents=True, exist_ok=False)
        initial = await tool("import_dxf", path=str(fixture), source_unit="mm", **guard(current))
        measured = await tool("measure_bounds", document_id=initial["document_id"])
        assert initial["entity_counts"] == {"POLYLINE": 717, "CIRCLE": 2}
        assert abs(measured["bounds"]["width"] - 279.44) < 0.005
        assert abs(measured["bounds"]["height"] - 225) < 0.005

        roundtrip = output / "竹-兼容验证.dxf"
        await tool("export_dxf", path=str(roundtrip), **guard(initial))
        original = read_dxf(fixture, "mm")
        output_dxf = read_dxf(roundtrip, "mm")
        assert [item.geometry for item in original.entities] == [item.geometry for item in output_dxf.entities]
        assert [(item.layer, item.color) for item in original.entities] == [
            (item.layer, item.color) for item in output_dxf.entities
        ]
        assert original.layers == output_dxf.layers

        added = await tool("create_circle", center_mm=[0, 0], radius_mm=5, **guard(initial))
        circle = await tool("get_entity", document_id=initial["document_id"], entity_id=added["entity_id"])
        marked = await tool("get_selection", document_id=initial["document_id"])
        assert circle["radius"] == 5 and circle["center"] == [0, 0]
        assert marked["entities"] == [{"id": circle["id"], "type": "CIRCLE"}]
        after = await tool("get_document")
        undo = await tool("undo", **guard(after))
        redo = await tool("redo", **guard(undo))
        counts = [after["entity_count"], undo["entity_count"], redo["entity_count"]]
        assert counts == [720, 719, 720]

        project = output / "竹-Codex验收.cad.json"
        await tool("save_project_as", path=str(project), **guard(redo))
        reopened = await tool("open_project", path=str(project), **guard(redo))
        assert reopened["entity_count"] == 720 and reopened["document_id"] != initial["document_id"]
        circle_reopened = await tool("get_entity", document_id=reopened["document_id"], entity_id=circle["id"])
        assert circle == circle_reopened

        edited = output / "竹-Codex验收.dxf"
        await tool("export_dxf", path=str(edited), **guard(reopened))
        assert len(read_dxf(edited, "mm").entities) == 720
        assert sha256(fixture) == source_hash

    report = {
        "input": {"path": str(fixture), "sha256": source_hash, "entity_counts": initial["entity_counts"]},
        "measured_mm": measured["bounds"],
        "create_undo_redo": counts,
        "circle_after_reopen": circle_reopened,
        "artifacts": [{"file": path.name, "size": path.stat().st_size, "sha256": sha256(path)}
                      for path in (roundtrip, project, edited)],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (output / "结果.json").write_text(text, encoding="utf-8")
    print(text, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    workspace, output = args.workspace.resolve(), args.out.resolve()
    if not output.is_relative_to(workspace):
        parser.error("output must be inside the workspace")
    asyncio.run(check(workspace, output))


if __name__ == "__main__":
    main()

