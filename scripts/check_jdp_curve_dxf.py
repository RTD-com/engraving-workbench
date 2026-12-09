"""Read a single-shape DXF and check one of the three curve reference cases."""

import argparse
import json
from math import dist, fsum, isclose
from pathlib import Path

from engraving.document import WorkbenchError
from engraving.geometry import bounds_of
from engraving.regions import net_area
from engraving.segments import is_closed, segments_of
from engraving.storage import UNIT_CODES, dxf_source_sha256, preflight_dxf, read_dxf, require_dxf_source

from make_jdp_curve_references import CASES, expected_geometry


LIMITS = {"position_mm": 0.01, "length_mm": 0.02, "area_mm2": 0.1}
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_SEGMENTS = 4096


def inspect(case: str, path: Path, source_unit: str | None):
    """Read only; require explicit or documented units and never join or close geometry."""
    report = {"case_id": case, "scope": "reference_measurements_only", "units": "mm",
              "tolerances": LIMITS, "match": False, "status": "blocked"}
    try:
        if path.suffix.lower() != ".dxf":
            raise WorkbenchError("INVALID_FILE", "请选择 .dxf 文件。")
        if not path.is_file():
            raise WorkbenchError("FILE_NOT_FOUND", "找不到 DXF 文件。")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise WorkbenchError("FILE_LIMIT", "核对只接受不超过 16 MiB 的对照文件。")
        digest = dxf_source_sha256(path)
        preflight = preflight_dxf(path, source_unit)
        require_dxf_source(path, digest)
        report.update(
            dxf_version=preflight["dxf_version"],
            modelspace_count=preflight["modelspace_count"],
            entity_types=preflight["types"],
            source_units=preflight["units"] | {"explicit_unit": source_unit},
        )
        unit_error = preflight["units"]["error"]
        if unit_error is not None:
            raise WorkbenchError(unit_error["code"], unit_error["message"])
        if preflight["modelspace_count"] != 1:
            raise WorkbenchError("REFERENCE_ENTITY_COUNT", "对照只接受模型空间中的一个图形。")
        if not preflight["ready_to_import"]:
            issue = preflight["issues"][0]
            raise WorkbenchError(issue["reason"], issue["message"])
        drawing = read_dxf(path, source_unit)
        require_dxf_source(path, digest)
        shape, = (item.geometry for item in drawing.entities)
        edges = segments_of(shape)
        if not 1 <= len(edges) <= MAX_SEGMENTS:
            raise WorkbenchError("REFERENCE_SEGMENT_COUNT", "没有可量测的线段，或超过 4096 段。")
        closed = is_closed(shape)
        expected = expected_geometry(case)
        box = bounds_of(shape)
        bounds = (box.min_x, box.min_y, box.max_x, box.max_y)
        length = fsum(edge.length for edge in edges)
        area = net_area((shape,)) if closed else None
        anchor = expected["checkpoint_mm"]
        distance = min(dist(anchor, edge.at(edge.closest_parameter(anchor))) for edge in edges)
        actual = {"closed": closed, "bounds_mm": bounds, "length_mm": length, "area_mm2": area,
                  "checkpoint_mm": anchor, "checkpoint_distance_mm": distance,
                  "start_mm": edges[0].start, "end_mm": edges[-1].end}
        start, end = expected["start_mm"], expected["end_mm"]
        position_tol = LIMITS["position_mm"]
        checks = {
            "closed": closed == expected["closed"],
            "bounds": all(abs(a - b) <= position_tol for a, b in zip(bounds, expected["bounds_mm"], strict=True)),
            "length": isclose(length, expected["length_mm"], rel_tol=0, abs_tol=LIMITS["length_mm"]),
            "area": (area is None if expected["area_mm2"] is None else
                     area is not None and isclose(area, expected["area_mm2"], rel_tol=0, abs_tol=LIMITS["area_mm2"])),
            "checkpoint": distance <= position_tol,
        }
        if not expected["closed"]:
            a, b = actual["start_mm"], actual["end_mm"]
            checks["open_endpoints"] = min(max(dist(a, start), dist(b, end)),
                                           max(dist(a, end), dist(b, start))) <= position_tol
        match = all(checks.values())
        return report | {"status": "match" if match else "mismatch", "match": match, "checks": checks,
                         "expected": expected, "actual": actual, "source_sha256": digest}
    except WorkbenchError as error:
        return report | {"error": {"code": error.code, "message": str(error)}}
    except (ValueError, OverflowError, OSError):
        return report | {"error": {"code": "UNMEASURABLE_DXF", "message": "轮廓无效，或无法读取对照文件。"}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("dxf", type=Path)
    parser.add_argument("--source-unit", choices=UNIT_CODES)
    args = parser.parse_args()
    result = inspect(args.case, args.dxf, args.source_unit)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return {"match": 0, "mismatch": 1, "blocked": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
