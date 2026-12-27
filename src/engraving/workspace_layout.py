"""Versioned, atomic desktop preferences; never a drawing or a serialized Qt object."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

VERSION = 1
MAX_BYTES = 8192
PAGES = ("properties", "layers", "operations")
SIDES = ("left", "right")
Rect = tuple[int, int, int, int]  # logical desktop pixels; negative monitor origins are valid


@dataclass(frozen=True)
class Layout:
    window: Rect | None = None
    maximized: bool = False
    visibility: str = "auto"
    page: str = "properties"
    side: str = "right"
    floating: Rect | None = None
    dock_width: int = 232
    trace_side: str = "right"  # position only, never a live job or an active tool


@dataclass(frozen=True)
class Loaded:
    layout: Layout = Layout()
    status: str = "missing"

    @property
    def writable(self):
        return self.status not in {"newer", "unreadable", "oversized"}


def _rect(value):
    if value is None:
        return None
    if (not isinstance(value, (tuple, list)) or len(value) != 4 or
            any(type(v) is not int or abs(v) > 1_000_000 for v in value) or min(value[2:]) < 1):
        raise ValueError("invalid layout rectangle")
    return tuple(value)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate layout field")
    return result


def decode_layout(raw: bytes) -> Loaded:
    if len(raw) > MAX_BYTES:
        return Loaded(status="oversized")
    try:
        v = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(v, dict) or type(v.get("version")) is not int:
            raise ValueError("missing version")
        version = v.pop("version")
        if version > VERSION:
            return Loaded(status="newer")
        if version == 0:
            # Documented minimal interchange, NOT an inferred legacy JDPaint CFG.
            if (set(v) != {"inspector_visible", "dock_side"} or type(v["inspector_visible"]) is not bool
                    or v["dock_side"] not in SIDES):
                raise ValueError("invalid v0 layout")
            return Loaded(Layout(visibility="shown" if v["inspector_visible"] else "hidden",
                                 side=v["dock_side"]), "migrated")
        if (version != VERSION or set(v) != set(Layout.__dataclass_fields__) or
                type(v["maximized"]) is not bool or v["visibility"] not in ("auto", "shown", "hidden") or
                v["page"] not in PAGES or v["side"] not in SIDES or v["trace_side"] not in SIDES or
                type(v["dock_width"]) is not int or not 1 <= v["dock_width"] <= 65535):
            raise ValueError("invalid layout schema")
        return Loaded(Layout(**{**v, "window": _rect(v["window"]), "floating": _rect(v["floating"])}), "ready")
    except (ValueError, RecursionError):
        return Loaded(status="invalid")


def read_layout(path: Path | None) -> Loaded:
    if path is None:
        return Loaded()
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return Loaded(status="unreadable")
        with path.open("rb") as stream:
            return decode_layout(stream.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return Loaded()
    except OSError:
        return Loaded(status="unreadable")


def write_layout(path: Path, layout: Layout) -> bool:
    packet = json.dumps({"version": VERSION, **asdict(layout)}, allow_nan=False).encode("utf-8")
    if not read_layout(path).writable or decode_layout(packet).status != "ready":
        return False
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".layout-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(packet)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        return True
    except OSError:
        return False
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def fit_to_screens(rect: Rect, screens: tuple[Rect, ...]) -> Rect:
    """Pick an actual screen, not its virtual union. Use primary (first) for gaps/ties."""
    if not screens:
        return rect
    x, y, w, h = rect

    def overlap(screen):
        sx, sy, sw, sh = screen
        return max(0, min(x + w, sx + sw) - max(x, sx)) * max(0, min(y + h, sy + sh) - max(y, sy))

    sx, sy, sw, sh = max(screens, key=overlap)
    w, h = min(w, sw), min(h, sh)
    return min(max(x, sx), sx + sw - w), min(max(y, sy), sy + sh - h), w, h
