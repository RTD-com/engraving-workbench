"""Document identity, selection and edit history."""

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .geometry import Geometry, geometry_dict, geometry_type


class WorkbenchError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    color: int = 7
    off: bool = False
    frozen: bool = False
    locked: bool = False

    @property
    def visible(self) -> bool:
        return not (self.off or self.frozen)

    def as_dict(self) -> dict:
        return {"name": self.name, "color": self.color, "off": self.off,
                "frozen": self.frozen, "locked": self.locked}


@dataclass(frozen=True, slots=True)
class Entity:
    id: str
    geometry: Geometry
    layer: str = "0"
    color: int = 256

    def as_dict(self) -> dict:
        return {"id": self.id, "type": geometry_type(self.geometry),
                "layer": self.layer, "color": self.color, **geometry_dict(self.geometry)}


@dataclass(frozen=True, slots=True)
class CamOperation:
    id: str
    request_id: str
    plan_hash: str
    source_hash: str
    entity_ids: tuple[str, ...]
    settings_json: str


@dataclass(frozen=True, slots=True)
class Drawing:
    layers: tuple[Layer, ...] = (Layer("0"),)
    entities: tuple[Entity, ...] = ()
    cam_operations: tuple[CamOperation, ...] = ()


class Document:
    def __init__(self, drawing: Drawing = Drawing(), *, source_path: Path | None = None,
                 project_path: Path | None = None):
        self.id = uuid4().hex
        self.revision = 0
        self.source_path = source_path
        self.project_path = project_path
        self.selection: tuple[str, ...] = ()
        self._saved = drawing
        self._history = [drawing]
        self._index = 0

    @property
    def drawing(self) -> Drawing:
        return self._history[self._index]

    @property
    def dirty(self) -> bool:
        return self.drawing is not self._saved

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._history) - 1

    def edit(self, drawing: Drawing) -> None:
        self._history[self._index + 1:] = [drawing]
        self._index += 1
        self._change_revision()

    def undo(self) -> None:
        if not self.can_undo:
            raise WorkbenchError("NO_UNDO", "没有可撤销的编辑。")
        self._index -= 1
        self._change_revision()

    def redo(self) -> None:
        if not self.can_redo:
            raise WorkbenchError("NO_REDO", "没有可重做的编辑。")
        self._index += 1
        self._change_revision()

    def _change_revision(self) -> None:
        self.revision += 1
        visible = {layer.name.casefold() for layer in self.drawing.layers if layer.visible}
        live = {entity.id for entity in self.drawing.entities if entity.layer.casefold() in visible}
        self.selection = tuple(entity_id for entity_id in self.selection if entity_id in live)

    def saved(self, path: Path) -> None:
        self.project_path = path
        self._saved = self.drawing

