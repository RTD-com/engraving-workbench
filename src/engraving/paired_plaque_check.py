"""A bounded, non-executable record of both verified plaques and every level."""

from hashlib import sha256
import json
from pathlib import Path
from typing import Callable

from .document import WorkbenchError
from .storage import _atomic_write

SUFFIX = ".paired-plaque-check.json"
FORMAT = "engraving-workbench-paired-plaque-check"
SCOPE = "offline_paired_plaque_acceptance_summary_only"
VERSION = 1
MAX_BYTES = 64 * 1024


def _level_summary(level: dict) -> dict:
    boxes = [path["bounds_mm"] for path in level["paths"]]
    # Bounds of cutter centerlines in work coordinates. The preview has
    # already accounted for true arc extrema; do not use endpoints or stock.
    return {"z_mm": level["z_mm"], "cut_path_count": len(boxes),
            "centerline_bounds_mm": [min(b["min_x"] for b in boxes), min(b["min_y"] for b in boxes),
                                     max(b["max_x"] for b in boxes), max(b["max_y"] for b in boxes)]}


def build_check(verified: dict) -> dict:
    jobs = []
    for job in verified["preview"]["jobs"]:
        piece = job["preview"]
        jobs.append({
            "label": job["label"], "role_layers": {k: v["layer"] for k, v in piece["roles"].items()},
            "work_origin_mm": piece["work_origin_mm"], "stock_bounds_mm": piece["stock_bounds_mm"],
            "stages": [{"kind": stage["kind"],
                        "tool_diameter_mm": stage["preview"]["parameters"]["tool_diameter_mm"],
                        "levels": [_level_summary(level) for level in stage["preview"]["levels"]]}
                       for stage in piece["stages"]],
        })
    return {"format": FORMAT, "scope": SCOPE, "schema_version": VERSION, "units": "mm",
            "recipe_sha256": verified["recipe_sha256"], "machine_acceptance": "not_assessed",
            "cross_piece_transitions": "not_generated", "jobs": jobs}


def write_check(path: Path, report: dict, check_live: Callable[[], None]) -> dict:
    try:
        payload = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        raw = payload.encode("utf-8")
    except (UnicodeError, ValueError) as error:
        raise WorkbenchError("INVALID_PAIRED_CHECK", "离线清单含无效文字或数值，未保存。") from error
    if len(raw) > MAX_BYTES:
        raise WorkbenchError("PAIRED_CHECK_LIMIT", "离线清单超过 64 KiB，未保存。")

    digest = None

    def verify(temporary):
        nonlocal digest
        with temporary.open("rb") as stream:
            actual = stream.read(MAX_BYTES + 1)
        if actual != raw:
            raise WorkbenchError("IO_ERROR", "双木牌验收清单落盘与预期不符。")
        digest = sha256(actual).hexdigest()
        check_live()

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"filename": path.name, "sha256": digest, "bytes_written": size,
            "recipe_sha256": report["recipe_sha256"], "scope": SCOPE, "schema_version": VERSION,
            "units": "mm", "job_count": len(report["jobs"]), "machine_acceptance": "not_assessed"}
