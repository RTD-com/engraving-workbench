"""Create three synthetic, geometry-only R12 references for a JDP comparison."""

import argparse
from hashlib import sha256
import json
from math import pi, sqrt
from pathlib import Path

import ezdxf

RIGHT = (40, 5)
LEFT = (10, 5)
TOP = (25, 20)
CENTER = (25, 5)
RADIUS = 15
CASES = {
    "straight-control": (False, False),
    "open-curve": (False, True),
    "closed-curve": (True, True),
}


def expected_geometry(case):
    closed, curved = CASES[case]
    return {
        "closed": closed,
        "start_mm": RIGHT, "end_mm": RIGHT if closed else LEFT,
        "last_explicit_point_mm": LEFT,
        "checkpoint_mm": TOP if curved else CENTER,
        "bounds_mm": (10, 5, 40, 20 if curved else 5),
        "length_mm": (RADIUS * pi if curved else 30) + (30 if closed else 0),
        "area_mm2": pi * RADIUS**2 / 2 if closed else None,
    }


def generate(destination: Path):
    # A fresh directory prevents replacing an earlier capture or another drawing.
    destination.mkdir()
    references = []
    for case, (closed, curved) in CASES.items():
        doc = ezdxf.new("R12")
        space = doc.modelspace()
        if curved:
            # Upper semicircle in two exact quadrants; only the closed flag
            # adds the straight last-to-first chord to the same vertex list.
            b = sqrt(2) - 1
            space.add_polyline2d([(*RIGHT, b), (*TOP, b), (*LEFT, 0)], format="xyb", close=closed)
        else:
            space.add_line(RIGHT, LEFT)
        path = destination / f"{case}.dxf"
        doc.saveas(path)
        references.append({
            "case_id": case, "file": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
            **expected_geometry(case),
        })

    expected = {"schema_version": 1, "source": "synthetic_geometry_reference", "source_unit": "mm",
                "dxf_version": "AC1009", "references": references}
    blanks = {
        "original_version": None, "drawing_entry_and_options": None, "native_file": None, "native_sha256": None,
        "exchange_file": None, "exchange_sha256": None, "exchange_options": None, "exchange_source_unit": None,
        "observed": {field: None for field in (
            "start_mm", "end_mm", "checkpoint_mm", "bounds_mm", "closed", "length_mm", "area_mm2", "entity_types",
        )},
        "preflight_first_issue": None, "notes": None,
    }
    evidence = {"schema_version": 1, "status": "awaiting_original_observation", "captures": [
        {"case_id": row["case_id"], **blanks} for row in references
    ]}
    for name, value in (("reference.json", expected), ("observation-template.json", evidence)):
        with (destination / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, allow_nan=False)
            stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory under an existing parent; never overwritten")
    args = parser.parse_args()
    try:
        generate(args.destination)
    except FileExistsError as error:
        parser.exit(2, f"Refusing to overwrite an existing path: {error.filename}\n")
    except OSError as error:
        parser.exit(2, f"Could not write references: {error}\n")


if __name__ == "__main__":
    main()
