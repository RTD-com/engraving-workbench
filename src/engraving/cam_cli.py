"""Offline DXF/project cutter-centre preview for headless use."""

import argparse
import json
from pathlib import Path
import sys

from .commands import Commands
from .document import WorkbenchError


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成离线二维刀路 JSON，不写入工程或控制器。")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--drawing", required=True)
    parser.add_argument("--settings", required=True, help="工作区内的刀路参数 JSON")
    parser.add_argument("--source-unit", choices=("mm", "cm", "m", "in", "ft"))
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--entity", action="append")
    selection.add_argument("--all-entities", action="store_true")
    args = parser.parse_args(argv)
    root = args.workspace.resolve()

    def inside(path):
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "文件必须在工作区内。")
        return target

    try:
        source, settings = inside(args.drawing), inside(args.settings)
        if settings.stat().st_size > 65536:
            raise WorkbenchError("INVALID_ARGUMENT", "参数 JSON 过大。")
        spec = json.loads(settings.read_text(encoding="utf-8"))
        commands = Commands()
        if source.name.lower().endswith(".cad.json"):
            commands.open_project(source, **commands.guard())
        else:
            commands.import_dxf(source, source_unit=args.source_unit, **commands.guard())
        ids = ([e.id for e in commands.document.drawing.entities] if args.all_entities else args.entity)
        output = commands.cam_preview(ids, spec, **commands.guard())
        print(json.dumps(output, ensure_ascii=True, allow_nan=False))
        return 0
    except (OSError, ValueError, WorkbenchError) as error:
        print(json.dumps({"code": getattr(error, "code", "INVALID_ARGUMENT"), "message": str(error)},
                         ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
