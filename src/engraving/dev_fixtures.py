"""Opt-in development inputs. Desktop, MCP and production jobs do not use this module."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
from typing import BinaryIO, Literal


Role = Literal["design", "reference", "support"]
_MAX_INDEX_BYTES = 128 * 1024
_MAX_INDEX_ENTRIES = 1024
_CHECKSUM = re.compile(r"([a-fA-F0-9]{64}) [ *](.+)")
_DESIGNS = {".jdp", ".dxf"}
# A pre-parsed NPZ can contain design arrays and archived trajectories together.
# A mixed file is never made available through the design-only reader.
_REFERENCES = {".eng", ".npz", ".json", ".png", ".jpg", ".jpeg"}
_ROLES: tuple[Role, ...] = ("design", "reference", "support")


class FixtureSetupError(ValueError):
    """Missing or unsafe developer fixture configuration."""


@dataclass(frozen=True, slots=True)
class FixtureEntry:
    relative_name: str
    sha256: str
    role: Role


@dataclass(frozen=True, slots=True)
class FixtureWorkspace:
    fixture_root: Path | None
    output_root: Path
    entries: tuple[FixtureEntry, ...]

    def listed(self, role: Role) -> tuple[FixtureEntry, ...]:
        return tuple(entry for entry in self.entries if entry.role == role)

    def _open(self, name: str, role: Role) -> BinaryIO:
        if self.fixture_root is None:
            raise FixtureSetupError("未配置开发资料库（ENGRAVING_FIXTURES）。")
        if not any(entry.relative_name == name and entry.role == role for entry in self.entries):
            raise FixtureSetupError("文件未登记为请求的角色，不能读取。")
        try:
            return _regular_input(self.fixture_root, name).open("rb")
        except OSError as error:
            raise FixtureSetupError("无法读取登记的资料文件；请核对本地检出。") from error

    def open_design(self, name: str) -> BinaryIO:
        """Only design containers. The decoder must still select design records."""
        return self._open(name, "design")

    def open_reference(self, name: str) -> BinaryIO:
        """Only for independent comparison; never pass this handle to a generator."""
        return self._open(name, "reference")


def _scope_name(name: str) -> str:
    chunks = name.split("/")
    if (any(not c or c in {".", ".."} or c != c.strip() or c.endswith(".") or
            PureWindowsPath(c).is_reserved() for c in chunks)
            or any(c in '<>:"\\|?*' or ord(c) < 32 for c in name)
            or any(c.casefold() in {".git", ".hg", ".svn"} for c in chunks)):
        raise FixtureSetupError("清单含非安全的相对路径。")
    return name


def _role(name: str) -> Role:
    extension = PurePosixPath(name).suffix.casefold()
    if extension in _DESIGNS:
        return "design"
    if extension in _REFERENCES:
        return "reference"
    return "support"


def _regular_input(root: Path, name: str) -> Path:
    cur = root
    for part in _scope_name(name).split("/"):
        cur = cur / part
        meta = cur.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise FixtureSetupError("开发资料不接受符号链接或重解析路径。")
    if not stat.S_ISREG(meta.st_mode) or not cur.resolve(strict=True).is_relative_to(root):
        raise FixtureSetupError("开发资料必须是资料目录内的普通文件。")
    return cur


def _entries(root: Path) -> tuple[FixtureEntry, ...]:
    try:
        with _regular_input(root, "SHA256SUMS").open("rb") as stream:
            raw = stream.read(_MAX_INDEX_BYTES + 1)
    except OSError as error:
        raise FixtureSetupError("找不到可读的 SHA256SUMS 资料清单。") from error
    if not raw or len(raw) > _MAX_INDEX_BYTES:
        raise FixtureSetupError("资料清单为空或超出大小限制。")
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as error:
        raise FixtureSetupError("资料清单须为 UTF-8。") from error
    rows, seen = [], set()
    for i, line in enumerate(lines, 1):
        if not line:
            continue
        match = _CHECKSUM.fullmatch(line)
        if match is None or len(rows) >= _MAX_INDEX_ENTRIES:
            raise FixtureSetupError(f"资料清单第 {i} 行格式无效或超出条目限制。")
        sha, name = match.groups()
        name = _scope_name(name)
        identity = name.casefold()
        if identity in seen or identity == "sha256sums":
            raise FixtureSetupError(f"资料清单第 {i} 行重复或引用清单自身。")
        seen.add(identity)
        rows.append(FixtureEntry(name, sha.lower(), _role(name)))
    if not rows:
        raise FixtureSetupError("资料清单没有任何文件条目。")
    return tuple(rows)


def _overlap(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def _code_roots() -> tuple[Path, ...]:
    # Source location catches execution from another directory. The cwd check
    # catches an installed developer command invoked from a source checkout.
    roots = []
    for anchor in (Path(__file__).resolve().parent, Path.cwd().resolve()):
        for p in (anchor, *anchor.parents):
            if (p / ".git").exists():
                roots.append(p)
                break
    return tuple(dict.fromkeys(roots))


def load_fixture_workspace(
    output_dir: str | Path, *, environ: Mapping[str, str] | None = None,
    source_roots: Sequence[Path] | None = None,
) -> FixtureWorkspace:
    """Read only manifest metadata. No source file is loaded or output created."""
    environment = os.environ if environ is None else environ
    raw = environment.get("ENGRAVING_FIXTURES")
    try:
        target = Path(output_dir).expanduser().resolve()
        root = Path(raw).expanduser().resolve(strict=True) if raw else None
    except (ValueError, OSError, RuntimeError) as error:
        raise FixtureSetupError("开发资料目录或输出目录无效。") from error
    if root is not None and not root.is_dir():
        raise FixtureSetupError("ENGRAVING_FIXTURES 必须指向独立的资料目录。")
    code = _code_roots() if source_roots is None else tuple(p.resolve() for p in source_roots)
    if (any(_overlap(target, p) or (root is not None and _overlap(root, p)) for p in code)
            or (root is not None and _overlap(target, root))):
        raise FixtureSetupError("源码、私有资料和输出目录必须彼此隔离，不能互相包含。")
    return FixtureWorkspace(root, target, _entries(root) if root is not None else ())


def _synthetic_payloads() -> dict[str, bytes]:
    # Each example is built here from arbitrary small design geometry, never
    # from an authorized fixture, an exported toolpath, or archive coordinates.
    import ezdxf

    grouped = {
        "schema": "dev-grouped-curves-v1", "unit": "mm",
        "groups": [
            {"id": "outer-demo", "curves": [
                {"id": "cubic-a", "type": "cubic_bezier", "points": [[3, 4], [6, 13], [12, 2], [17, 8]]},
                {"id": "segment-b", "type": "line", "points": [[17, 8], [21, 5]]},
            ]},
            {"id": "detail-demo", "curves": [
                {"id": "arc-c", "type": "arc", "center": [27, -4], "radius": 3, "start_deg": 20, "sweep_deg": 125},
            ]},
        ],
    }
    heightfield = {
        "schema": "dev-heightfield-v1", "unit": "mm", "axis_order": "yx",
        "origin_xy_mm": [-6.0, 11.0], "pitch_xy_mm": [0.5, 1.25],
        "height_z_mm": [[0.0, 0.7, 1.1, 0.2], [0.4, 2.3, 1.6, 0.6], [1.3, 0.8, 0.3, 0.0]],
    }
    doc = ezdxf.new("R12")
    for layer in ("PANEL_A_STROKE", "PANEL_A_CUT", "PANEL_B_STROKE", "PANEL_B_CUT"):
        doc.layers.new(layer)
    model = doc.modelspace()
    model.add_polyline2d([(-19, 3, 0), (-13, 8, 0.25), (-9, 5, 0)], format="xyb",
                         dxfattribs={"layer": "PANEL_A_STROKE"})
    model.add_polyline2d([(-22, 0), (-5, 0), (-5, 12), (-22, 12)], close=True,
                         dxfattribs={"layer": "PANEL_A_CUT"})
    model.add_arc((18, 4), 3, 30, 210, dxfattribs={"layer": "PANEL_B_STROKE"})
    model.add_polyline2d([(11, -3, 0), (27, -3, 0.55), (27, 10, 0), (11, 10, 0)], format="xyb", close=True,
                         dxfattribs={"layer": "PANEL_B_CUT"})
    stream = io.StringIO()
    doc.write(stream)
    return {
        "grouped-curves.json": (json.dumps(grouped, indent=2) + "\n").encode("utf-8"),
        "asymmetric-heightfield.json": (json.dumps(heightfield, indent=2) + "\n").encode("utf-8"),
        "two-panel-lines.dxf": doc.encode(stream.getvalue()),
    }


def _acceptance_payloads() -> dict[str, bytes]:
    import ezdxf
    from ezdxf.math import Matrix44
    from math import radians

    small = _synthetic_payloads()
    relief = json.loads(small["asymmetric-heightfield.json"])
    relief.update(origin_xy_mm=[2, 0], pitch_xy_mm=[1, .5],
                  groups=json.loads(small["grouped-curves.json"])["groups"])
    relief["groups"][0]["curves"].append(
        {"id": "poly-d", "type": "polyline", "points": [[21, 5], [23, 7], [24, 4]]})
    relief["groups"][1]["curves"][0]["center"] = [27, 9]
    relief["height_z_mm"] = [
        [max(0, 4 - ((x-7)**2 + (y-8)**2)/9, 2 - ((x-24)**2 + (y-23)**2)/16)
         for x in range(33)] for y in range(33)]
    result = {"relief.json": json.dumps(relief).encode()}
    for name, holes in (("base", 2), ("plus", 3), ("minus", 1)):
        doc = ezdxf.new("R12")
        layer = "DRAW" if name == "base" else "SHIFT"
        doc.layers.new(layer)
        m = doc.modelspace()
        for x in (4, 34):
            m.add_polyline2d([(x-4, 0), (x+6, 0), (x+6, 12), (x-4, 12)], close=True)
        for x in (4, 34, 37)[:holes]:
            m.add_circle((x, 3), 1)
        m.add_polyline2d([(2, 7, -.5), (5, 9, 0), (7, 8, 0)], format="xyb")
        m.add_polyline2d([(31, 6), (32, 8), (33, 6), (31, 6)])
        m.add_polyline2d([(35, 6), (38, 9), (35, 9), (38, 6)])
        for _ in range(2):
            m.add_line((1, 1), (4, 1))
        m.add_line((4.002, 1), (8, 1))
        for entity in m:
            entity.dxf.layer = layer
            if name != "base":
                entity.transform(Matrix44.z_rotate(radians(17)) @ Matrix44.translate(-60, -40, 0))
        stream = io.StringIO()
        doc.write(stream)
        result[name + ".dxf"] = doc.encode(stream.getvalue())
    return result


def write_synthetic_samples(workspace: FixtureWorkspace, *, acceptance: bool = False) -> tuple[Path, ...]:
    """Write public synthetic examples into a new explicit directory."""
    root = workspace.output_root
    try:
        canonical = root.resolve()
    except (ValueError, OSError, RuntimeError) as error:
        raise FixtureSetupError("输出目录无效。") from error
    if (canonical != root or any(_overlap(root, p) for p in _code_roots())
            or (workspace.fixture_root is not None and _overlap(root, workspace.fixture_root))):
        raise FixtureSetupError("输出目录已改变或不在源码与私库之外。")
    payloads = _acceptance_payloads() if acceptance else _synthetic_payloads()
    written = []
    try:
        root.mkdir()  # No intermediate folders and no reusing an existing output.
    except OSError as error:
        raise FixtureSetupError("输出目录必须是存在父目录下的一个全新目录。") from error
    try:
        for name, body in payloads.items():
            path = root / name
            with path.open("xb") as stream:
                written.append(path)
                stream.write(body)
    except OSError as error:
        for path in written:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            root.rmdir()
        except OSError:
            pass
        raise FixtureSetupError("生成开发样件失败；未覆盖现有文件。") from error
    return tuple(written)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="开发用样件适配；不接入正式加工。")
    parser.add_argument("action", choices=("inspect", "synthesize", "acceptance"))
    parser.add_argument("--output-dir", required=True, help="源码和私库之外的输出目录")
    args = parser.parse_args(argv)
    try:
        ws = load_fixture_workspace(args.output_dir)
        if args.action == "inspect":
            print(json.dumps({"configured": ws.fixture_root is not None,
                              "counts": {role: len(ws.listed(role)) for role in _ROLES}}, ensure_ascii=False))
        else:
            files = write_synthetic_samples(ws, acceptance=args.action == "acceptance")
            print(json.dumps({"synthetic_files": [p.name for p in files]}, ensure_ascii=False))
    except FixtureSetupError as error:
        parser.exit(2, f"开发样件：{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
