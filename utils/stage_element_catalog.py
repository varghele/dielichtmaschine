"""Catalog of placeable stage elements (North Star stageplot set).

Every entry maps a StageElement.kind onto its SVG symbol in
resources/stageplot/<kind>.svg plus a display label, a real-world
default footprint in meters, and a palette category. The GUI palette,
the stage-plan canvas, and the printable plot all consume this one
table, so adding an element is one line (plus the SVG, which the
handoff already ships for all of these).

Fixtures dock to the trusses (gui/stage_move.py). A truss has a height of
its own, StageElement.z_height; that of a tower is its top (``height_on``).
"""

from dataclasses import dataclass
import os

from utils.paths import get_project_root

CATEGORY_STAGE = "Stage elements"
CATEGORY_TRUSS = "Trusses (static)"

#: Where a truss hangs until it is given another height.
TRUSS_HEIGHT_M = 4.0
#: The highest one that can be typed, and the lowest top of a tower.
HIGHEST_TRUSS_M, LOWEST_TOP_M = 30.0, 0.1


@dataclass(frozen=True)
class ElementSpec:
    kind: str
    label: str
    width: float    # default footprint, meters
    depth: float
    category: str


_SPECS = [
    # Stage elements
    ElementSpec("drum-riser", "Drum riser", 2.0, 2.0, CATEGORY_STAGE),
    ElementSpec("riser", "Riser", 2.0, 1.0, CATEGORY_STAGE),
    ElementSpec("wedge", "Wedge monitor", 0.6, 0.5, CATEGORY_STAGE),
    ElementSpec("amp", "Amp", 0.7, 0.5, CATEGORY_STAGE),
    ElementSpec("cab-4x12", "4x12 cab", 0.8, 0.4, CATEGORY_STAGE),
    ElementSpec("mic-stand", "Mic stand", 0.4, 0.4, CATEGORY_STAGE),
    ElementSpec("mic-boom", "Mic boom", 0.6, 0.6, CATEGORY_STAGE),
    ElementSpec("keys", "Keys", 1.4, 0.5, CATEGORY_STAGE),
    ElementSpec("di-box", "DI box", 0.3, 0.3, CATEGORY_STAGE),
    ElementSpec("distro", "Power distro", 0.6, 0.6, CATEGORY_STAGE),
    ElementSpec("foh", "FOH desk", 2.0, 1.0, CATEGORY_STAGE),
    ElementSpec("backdrop", "Backdrop", 6.0, 0.3, CATEGORY_STAGE),
    ElementSpec("stairs", "Stairs", 1.0, 0.8, CATEGORY_STAGE),
    ElementSpec("hazer", "Hazer", 0.5, 0.4, CATEGORY_STAGE),
    # Truss shapes
    ElementSpec("truss-straight", "Truss straight", 3.0, 0.3, CATEGORY_TRUSS),
    ElementSpec("truss-tower", "Truss tower", 0.5, 0.5, CATEGORY_TRUSS),
    ElementSpec("truss-corner", "Truss corner", 1.0, 1.0, CATEGORY_TRUSS),
    ElementSpec("truss-circle", "Truss circle", 3.0, 3.0, CATEGORY_TRUSS),
]

CATALOG = {spec.kind: spec for spec in _SPECS}
CATEGORIES = (CATEGORY_STAGE, CATEGORY_TRUSS)


def specs_for_category(category: str):
    return [spec for spec in _SPECS if spec.category == category]


def symbol_path(kind: str) -> str:
    return os.path.join(get_project_root(), "resources", "stageplot",
                        f"{kind}.svg")


def is_truss(kind: str) -> bool:
    spec = CATALOG.get(kind)
    return spec is not None and spec.category == CATEGORY_TRUSS


def is_tower(kind: str) -> bool:
    return kind == "truss-tower"


def height_on(truss, z_m: float) -> float:
    """How high a lamp hangs on a truss. On a straight truss, a corner or a
    ring at the height of the truss. The height of a tower is its top: a
    lamp keeps its own height ``z_m`` between the floor and there."""
    if is_tower(truss.kind):
        return min(max(z_m, 0.0), truss.z_height)
    return truss.z_height


def height_set(config, lamp, now: float, z_m: float) -> float:
    """The height a lamp (or its item) gets when the user sets ``z_m`` and
    it is at ``now``: on a tower between the floor and its top. The height it
    has, as a dialog shows it, is no other one: an old lamp above the top
    stays there while only its angle is changed."""
    tower = next((e for e in config.stage_elements if lamp.docked_to
                  and e.element_id == lamp.docked_to and is_tower(e.kind)),
                 None) if config else None
    if tower is None:
        return z_m
    return now if abs(z_m - now) < 0.0051 else height_on(tower, z_m)


def repair_towers(config) -> None:
    """A tower that is 0 m high holds no lamp above the floor. Early builds
    of v1.6 took such a height from the layer Ground: it becomes that of the
    highest lamp on it, without one that of a new tower. No lamp moves."""
    from config.models import primary_group
    for tower in config.stage_elements:
        if is_tower(tower.kind) and tower.z_height <= 0:
            tower.z_height = max(
                (lamp.get_effective_z(primary_group(config, lamp))
                 for lamp in config.fixtures
                 if tower.element_id and lamp.docked_to == tower.element_id),
                default=0.0)
            if tower.z_height <= 0:
                tower.z_height = TRUSS_HEIGHT_M


def goes_with(truss, z_m: float):
    """Which of its lamps get the new height ``z_m`` of a truss, before it
    has it: a function of the height of the lamp. All of them, on a tower
    only those that hang above a lower top."""
    if is_tower(truss.kind):
        lower = z_m < truss.z_height
        return lambda lamp_z: lower and lamp_z > z_m
    return lambda lamp_z: True


def make_element(kind: str, x: float = 0.0, y: float = 0.0):
    """A StageElement with the catalog's default footprint and a fresh
    stable element_id (docking references point at it)."""
    import uuid
    from config.models import StageElement
    spec = CATALOG[kind]
    return StageElement(kind=kind, x=x, y=y, width=spec.width,
                        depth=spec.depth,
                        element_id=uuid.uuid4().hex[:12])
