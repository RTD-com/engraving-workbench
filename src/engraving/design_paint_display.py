"""Screen-only projection of the A-213 appearance stack onto real entity items."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath

from .design_paint import binding_state
from .document import WorkbenchError
from .region_topology import inspect


def project(paints, by_id, items, prior_topology):
    """Style real items only; there are no fill proxies or extra geometric entities.

    Ordinary objects stay at z=0. A style group is one stack slot. Each even
    ring owns only its own visible face; a hole remains its own pickable edge.
    Rebuild after a drawing change, never from hover or per frame.
    """
    topology = {}  # per-view; release any groups not used in this drawing
    for slot, paint in enumerate(paints, 1):
        if binding_state(paint, by_id) != "current":
            continue
        faces = {}
        if paint.fill_rgb is not None:
            # Keep an invisible/missing hole from turning into a solid island.
            if any(key not in items for key in paint.ids):
                continue
            # binding_state has freshly verified all current geometry. An existing
            # certificate for these exact ordered IDs/coordinates also applies to
            # a new drawing snapshot containing only an unrelated edit.
            rings = prior_topology.get(paint.geometry_sha256)
            if rings is None:
                try:
                    review = inspect([by_id[key] for key in paint.ids])
                except (ValueError, WorkbenchError):
                    continue
                if not review["valid"]:
                    continue
                rings = tuple((r["id"], r["parent_id"], r["depth"]) for r in review["rings"])
            topology[paint.geometry_sha256] = rings
            children = {}
            for key, parent, _ in rings:
                children.setdefault(parent, []).append(key)
            for owner, _, depth in rings:
                if depth % 2:
                    continue
                face = QPainterPath(items[owner].path())
                face.closeSubpath()
                for child in children.get(owner, ()):
                    hole = QPainterPath(items[child].path())
                    hole.closeSubpath()
                    face.addPath(hole)
                face.setFillRule(Qt.FillRule.OddEvenFill)
                faces[owner] = face
        for key in paint.ids:
            if key in items:
                items[key].apply_design_paint(paint, faces.get(key), slot)
    return topology
