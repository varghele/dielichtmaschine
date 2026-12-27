# config/models.py

import logging
from dataclasses import dataclass, field, asdict, InitVar
from typing import Dict, List, NamedTuple, Optional, Tuple
import yaml
import xml.etree.ElementTree as ET
import errno
import inspect
import os
import stat
import sys
import tempfile
import time
import uuid

from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

logger = logging.getLogger(__name__)

# Prefer libyaml's C emitter/parser when the extension is present: the
# output text is IDENTICAL to the pure-python Dumper's (verified on real
# projects), but dumping is ~4x and parsing ~6x faster. On a real-sized
# project the pure-python path made every autosave a near-second UI
# freeze (2026-07-16 performance pass). The fallbacks keep environments
# without libyaml working unchanged.
try:
    _YAML_DUMPER = yaml.CDumper
    _YAML_SAFE_LOADER = yaml.CSafeLoader
except AttributeError:      # PyYAML built without libyaml
    _YAML_DUMPER = yaml.Dumper
    _YAML_SAFE_LOADER = yaml.SafeLoader


@dataclass
class FixtureMode:
    name: str
    channels: int


@dataclass
class Fixture:
    universe: int
    address: int
    manufacturer: str
    model: str
    name: str
    current_mode: str
    available_modes: List[FixtureMode]

    # Group membership - the source of truth (multi-group plan stage 1,
    # docs/multi-group-fixtures-plan.md). Order = the order the user
    # added them; groups[0] is the PRIMARY group ("first group wins"):
    # data color, orientation defaults, lighting role and export
    # intensity all come from it. Empty list = ungrouped.
    groups: List[str] = field(default_factory=list)

    # Legacy single-group constructor keyword, kept for the CSV/JSON
    # fixture import. Project files written before multi-group (only
    # `group:`) are rewritten by the schema 0 -> 1 step in
    # config/migrations.py, same rule. Consumed by __post_init__:
    # Fixture(group="X") becomes groups=["X"] ("" -> []) unless
    # `groups` was given too, in which case `groups` wins.
    # There is NO `fixture.group` attribute (the compat property was
    # removed in multi-group stage 5, v1.5.6): read the primary with
    # primary_group_name(fixture), write `fixture.groups`.
    group: InitVar[Optional[str]] = None

    type: str = "PAR"  # Default type if none specified
    x: float = 0.0     # X position in meters
    y: float = 0.0     # Y position in meters
    z: float = 0.0     # Z height in meters

    # Orientation using Euler angles (degrees)
    # Convention: Yaw (Z) -> Pitch (Y) -> Roll (X)
    mounting: str = "hanging"  # "hanging", "standing", "wall_left", "wall_right", "wall_back", "wall_front"
    yaw: float = 0.0           # Rotation around world Z (degrees, -180 to 180)
    pitch: float = 0.0         # Rotation around local Y after yaw (degrees, -90 to 90)
    roll: float = 0.0          # Rotation around local X after pitch (degrees, -180 to 180)

    # Override flags (True = use own value, False = use group default)
    orientation_uses_group_default: bool = True
    z_uses_group_default: bool = True

    # Stage layer assignment ("" = no layer). Layers are named Z-planes
    # (ground stack / mid-truss / top-truss); see StageLayer.
    layer: str = ""

    # Truss docking: element_id of the truss StageElement this fixture
    # hangs on ("" = not docked). A docked fixture is on the truss's
    # layer and goes along when the truss is moved, turned, shortened or
    # hung at another height.
    docked_to: str = ""

    # The number on the label of the real lamp, counted from 1 on each
    # truss; None = none. Only given by the user or when a lamp is hung
    # (utils/fixture_numbers.py), never by opening a project.
    number: Optional[int] = None

    # Definition provenance (GDTF plan Phase 2). "qxf" or "gdtf"; absent
    # in pre-GDTF configs, so the default keeps them loading unchanged.
    # The GDTF FixtureTypeID GUID enables exact re-resolution and GDTF
    # Share update checks; None for .qxf-sourced fixtures.
    definition_source: str = "qxf"
    gdtf_fixture_type_id: Optional[str] = None

    # Per-fixture DMX direction inversion (the last v1.5a yoke sliver):
    # a head whose physical pan/tilt runs opposite to its definition's
    # convention. Applied at the WIRE and EXPORT boundaries only (the
    # same places the yoke conversion lives) - solver/visualizer math
    # never sees it. Defaults keep every existing config identical.
    invert_pan: bool = False
    invert_tilt: bool = False

    # Venue calibration captured by the pre-flight (design doc 7.1):
    # physical-truth values the operator captured on site, e.g.
    # {"focus": 132, "zoom": 90}. Recorded per fixture in the CONFIG,
    # never in show blocks. Consumers arrive with the pre-flight
    # screen; empty dict = never calibrated.
    calibration: Dict = field(default_factory=dict)

    def __post_init__(self, group: Optional[str]):
        # Defensive: a YAML `groups:` key that is present but null.
        if self.groups is None:
            self.groups = []
        # Legacy migration: single `group` string -> one-element list
        # ("" -> stays ungrouped). An explicit non-empty `groups` wins.
        if not self.groups and group:
            self.groups = [group]

    def get_effective_orientation(self, group: Optional['FixtureGroup'] = None) -> tuple:
        """
        Get effective orientation values, considering group defaults if applicable.

        Returns:
            tuple: (mounting, yaw, pitch, roll)
        """
        if self.orientation_uses_group_default and group is not None:
            return (
                group.default_mounting,
                group.default_yaw,
                group.default_pitch,
                group.default_roll
            )
        return (self.mounting, self.yaw, self.pitch, self.roll)

    def get_effective_z(self, group: Optional['FixtureGroup'] = None) -> float:
        """Get effective Z height, considering group default if applicable."""
        if self.z_uses_group_default and group is not None:
            return group.default_z_height
        return self.z


def _saved_fixture(fixture) -> dict:
    """A fixture as the project file has it. The number only when there is
    one: projects without numbers stay as they were."""
    data = asdict(fixture)
    if data['number'] is None:
        del data['number']
    return data


# The InitVar's class-level default (None) is only needed while
# @dataclass generates __init__ (the default is captured there). Drop it
# so `fixture.group` raises AttributeError instead of silently reading
# None (multi-group stage 5 removed the compat property). Side effect:
# dataclasses.replace(fixture, ...) needs an explicit group=None.
del Fixture.group


def primary_group_name(fixture) -> str:
    """The fixture's PRIMARY group name (groups[0], "first group
    wins"), or "" when ungrouped."""
    return fixture.groups[0] if fixture.groups else ""


def primary_group(config, fixture) -> Optional['FixtureGroup']:
    """The fixture's PRIMARY group object (groups[0], "first group
    wins": data colour, orientation defaults, role, export intensity),
    or None when the fixture is ungrouped or its primary group name is
    not in ``config.groups``. The one lookup every consumer shares;
    only reads ``config.groups``, so duck-typed configs work too."""
    name = primary_group_name(fixture)
    return config.groups.get(name) if name else None


@dataclass
class Spot:
    name: str
    x: float = 0.0     # X position in meters
    y: float = 0.0     # Y position in meters
    z: float = 0.0     # Z height in meters (for 3D targeting)


@dataclass
class StageLayer:
    """A named part of the rig (ground stack, mid-truss, ...) to show,
    hide or edit alone.

    Fixtures opt in via Fixture.layer. Assigning a fixture to a layer snaps
    its Z to z_height; a truss has its own height. A layer with visible=False is omitted from the 2D
    stage plot and every 3D preview (fixtures on it still exist, patch, and
    export normally).
    """
    name: str
    z_height: float = 3.0   # nominal plane height in meters
    visible: bool = True


@dataclass
class StageElement:
    """A static, non-DMX object on the stage plan (riser, wedge, amp,
    FOH desk, truss shape, ...).

    ``kind`` keys into the stageplot symbol set (resources/stageplot/
    <kind>.svg, catalog in utils/stage_element_catalog.py). Purely
    visual/planning data: elements render on the 2D stage plan and the
    printable stage plot, participate in the layer system like
    fixtures, and carry no DMX meaning. Fixtures dock to trusses
    (Fixture.docked_to).
    """
    kind: str
    x: float = 0.0          # stage coords, meters, element center
    y: float = 0.0
    rotation: float = 0.0   # degrees, clockwise in the top view
    width: float = 1.0      # footprint in meters
    depth: float = 1.0
    label: str = ""         # optional user caption on the plan
    layer: str = ""         # StageLayer name; "" = unassigned.
    #   Placing a TRUSS makes a layer for it; docked fixtures join it.
    # Stable identity for docking references (Fixture.docked_to).
    element_id: str = ""
    # Hang height in meters, of a tower its top. Every truss has one, other
    # kinds none.
    z_height: Optional[float] = None

    def __post_init__(self):
        from utils.stage_element_catalog import TRUSS_HEIGHT_M, is_truss
        if self.z_height is None and is_truss(self.kind):
            self.z_height = TRUSS_HEIGHT_M


@dataclass
class StagePlane:
    """A face of the stage bounding cuboid for movement targeting."""
    name: str                                    # "Floor", "Ceiling", "Front", "Back", "Left", "Right"
    point: Tuple[float, float, float]            # Center of the face (meters)
    normal: Tuple[float, float, float]           # Inward-facing normal
    u_axis: Tuple[float, float, float]           # Tangent axis (pan maps to)
    v_axis: Tuple[float, float, float]           # Tangent axis (tilt maps to)


@dataclass
class MatrixGrid:
    """The group is a surface (docs/matrix-plan.md): which row each
    fixture is in. utils/matrix_grid.py works out the cells from it."""
    #: What the rows follow: "auto", "height" or "depth".
    rows_from: str = "auto"
    #: Rows set by hand, 0 at the top, by fixture name. Empty: from the
    #: stage plan. A row nobody is in is a gap.
    rows: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {"rows_from": self.rows_from, "rows": dict(self.rows)}

    @classmethod
    def from_dict(cls, data: Optional[Dict]) -> Optional['MatrixGrid']:
        if data is None:
            return None
        return cls(rows_from=data.get("rows_from", "auto"),
                   rows={str(name): int(row) for name, row
                         in (data.get("rows") or {}).items()})


@dataclass
class FixtureGroup:
    name: str
    fixtures: List[Fixture]
    color: str = '#808080'  # Default color for the group
    capabilities: Optional['FixtureGroupCapabilities'] = None  # Auto-detected sublane capabilities

    # Group-level defaults for orientation
    default_mounting: str = "hanging"
    default_yaw: float = 0.0
    default_pitch: float = 0.0
    default_roll: float = 0.0
    default_z_height: float = 3.0  # Default height in meters

    # User-assigned lighting role for autogen activation decisions
    lighting_role: str = ""  # "backbone", "accent", "ambient", "movement", "effect"

    # Max DMX intensity for export (0-255), used for brightness balancing across groups
    export_intensity: int = 255

    # Deterministic topology (v1.5 morphing prerequisite, decided
    # 2026-07-15): ``fixtures`` IS the canonical order every consumer
    # reads (Group:N targets, chase direction, morph routing).
    # ``fixture_order`` persists that order as a name list so it
    # survives fixture-list reshuffles; groups loaded without one
    # snapshot their derived order (zero behavior change for existing
    # configs). ``order_mode`` records how the order is maintained:
    # "manual" (the list as-is, user-arranged) or "spatial" (stage X,
    # then Y - the default for NEWLY created groups).
    fixture_order: List[str] = field(default_factory=list)
    order_mode: str = "manual"  # "manual" | "spatial"

    # None: a line of fixtures, as every group was before v1.6b.
    matrix: Optional[MatrixGrid] = None

    def apply_fixture_order(self) -> None:
        """Bring ``fixtures`` into the canonical order.

        Spatial mode re-derives from geometry; manual mode follows
        ``fixture_order`` (unknown names keep their current relative
        order, appended after the ordered ones). Always re-snapshots
        ``fixture_order`` to the resulting membership."""
        if self.order_mode == "spatial":
            self.fixtures.sort(key=lambda f: (f.x, f.y, f.name))
        elif self.fixture_order:
            # Names may repeat: the nth fixture of a name takes its nth place.
            places: Dict[str, List[int]] = {}
            for place, name in enumerate(self.fixture_order):
                places.setdefault(name, []).append(place)
            end = len(self.fixture_order)
            order = {}
            for fixture in self.fixtures:
                free = places.get(fixture.name)
                order[id(fixture)] = free.pop(0) if free else end
            self.fixtures.sort(key=lambda f: order[id(f)])
        self.fixture_order = [f.name for f in self.fixtures]

    def fixture_renamed(self, old: str, new: str) -> None:
        """A member has a new name: what is remembered by name follows."""
        self.fixture_order = [f.name for f in self.fixtures]
        if self.matrix is not None and old in self.matrix.rows \
                and new in self.fixture_order:
            self.matrix.rows[new] = self.matrix.rows[old]
            if old not in self.fixture_order:
                del self.matrix.rows[old]

    def sort_spatially(self) -> None:
        """Switch the group to spatial order (stage X, then Y)."""
        self.order_mode = "spatial"
        self.apply_fixture_order()

    def set_manual_order(self, names: List[str]) -> None:
        """Pin an explicit order (switches the group to manual mode)."""
        self.order_mode = "manual"
        self.fixture_order = list(names)
        self.apply_fixture_order()


@dataclass
class FixtureGroupCapabilities:
    """Capabilities of a fixture group, determining which sublanes to display."""
    has_dimmer: bool = False
    has_colour: bool = False
    has_movement: bool = False
    has_special: bool = False

    def to_dict(self) -> Dict:
        return {
            "has_dimmer": self.has_dimmer,
            "has_colour": self.has_colour,
            "has_movement": self.has_movement,
            "has_special": self.has_special
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'FixtureGroupCapabilities':
        return cls(
            has_dimmer=data.get("has_dimmer", False),
            has_colour=data.get("has_colour", False),
            has_movement=data.get("has_movement", False),
            has_special=data.get("has_special", False)
        )


def _write_ramp_keys(block, d: Dict, beats: bool = False) -> Dict:
    """Add the v1.7 edge-ramp and crossfade keys to ``d`` only when set
    (docs/timeline-ramps-plan.md D8): a block without ramps serializes
    exactly as before, so existing files re-save byte-identical and the
    compact serializer's template keys do not change."""
    suffix = "_beats" if beats else ""
    for name in ("ramp_in", "ramp_out"):
        value = getattr(block, name + suffix, 0.0)
        if value and value > 0:
            d[name + suffix] = value
    if getattr(block, "crossfade", False):
        d["crossfade"] = True
    return d


def _ramp_kwargs(data: Dict, ramps: bool = True, beats: bool = False) -> Dict:
    """from_dict counterpart of _write_ramp_keys: absent keys default to
    no ramp and no crossfade."""
    suffix = "_beats" if beats else ""
    kwargs = {"crossfade": bool(data.get("crossfade", False))}
    if ramps:
        kwargs["ramp_in" + suffix] = float(data.get("ramp_in" + suffix, 0.0) or 0.0)
        kwargs["ramp_out" + suffix] = float(data.get("ramp_out" + suffix, 0.0) or 0.0)
    return kwargs


def _write_spread_keys(block, d: Dict) -> None:
    """What a dimmer or movement block runs along, each key only when
    set."""
    if block.spread != "line":
        d["spread"] = block.spread
    if block.spread_mirror:
        d["spread_mirror"] = True
    if block.spread_blocks != 1:
        d["spread_blocks"] = block.spread_blocks


def spread_kwargs(source) -> Dict:
    """The direction fields of a dimmer or movement block, a riff's block
    or their saved form."""
    if not isinstance(source, dict):
        source = vars(source)
    return {"spread": source.get("spread", "line"),
            "spread_mirror": bool(source.get("spread_mirror", False)),
            "spread_blocks": int(source.get("spread_blocks", 1))}


def _write_look_keys(block, d: Dict) -> None:
    """The look of a colour block, each key only when set."""
    if block.look:
        d["look"] = block.look
    if block.effect_speed != "1":
        d["effect_speed"] = block.effect_speed
    if block.second_color:
        d["second_color"] = list(block.second_color)
    if block.second_role:
        d["second_role"] = block.second_role
    if block.look_text:
        d["look_text"] = block.look_text
    if block.look_picture:
        d["look_picture"] = block.look_picture
    if block.look_fit:
        d["look_fit"] = True
    if block.look_drift:
        d["look_drift"] = True


def look_kwargs(source) -> Dict:
    """The look fields of a colour block, a riff's colour block or their
    saved form."""
    get = source.get if isinstance(source, dict) else (
        lambda name: getattr(source, name))
    second = get("second_color")
    return {"look": get("look") or "",
            "effect_speed": str(get("effect_speed") or "1"),
            "second_color": [float(v) for v in second] if second else None,
            "second_role": get("second_role") or "",
            "look_text": str(get("look_text") or ""),
            "look_picture": str(get("look_picture") or ""),
            "look_fit": bool(get("look_fit")),
            "look_drift": bool(get("look_drift"))}


@dataclass
class DimmerBlock:
    """Dimmer sublane block - controls intensity and shutter effects."""
    start_time: float
    end_time: float
    intensity: float = 255.0  # 0-255
    strobe_speed: float = 0.0  # 0 = no strobe, >0 = strobe speed
    iris: float = 255.0  # 0-255, if applicable
    effect_type: str = "static"  # Rudiment effect type
    effect_speed: str = "1"  # Speed multiplier: "1/4", "1/2", "1", "2", "4", etc.
    direction: str = "down"  # Direction: "down"/"up" (waterfall), "in"/"out" (fade)
    chase_scope: str = "fixture"  # Chase scope: "fixture" (per-fixture) or "global" (cross-fixture)
    phase_offset_per_fixture: bool = False  # Per-fixture phase spread (pulse)
    build_fraction: float = 0.7  # Build portion of cascade (0.0-1.0)
    # What a travelling effect runs along (v1.6b, effects/spread.py):
    # "line" (the lane's fixtures), "column", "row", "diagonal", "centre".
    spread: str = "line"
    spread_mirror: bool = False  # both halves alike
    spread_blocks: int = 1       # so many neighbours act as one
    modified: bool = False  # True if user edited this block after riff insertion
    # v1.7 edge ramps (docs/timeline-ramps-plan.md D1/D3): seconds, like
    # start_time/end_time; 0 = hard edge. crossfade: this block fades
    # over the block it overlaps at its head (D4), set by the editor.
    ramp_in: float = 0.0
    ramp_out: float = 0.0
    crossfade: bool = False

    def to_dict(self) -> Dict:
        d = {
            "start_time": self.start_time,
            "end_time": self.end_time,
            "intensity": self.intensity,
            "strobe_speed": self.strobe_speed,
            "iris": self.iris,
            "effect_type": self.effect_type,
            "effect_speed": self.effect_speed,
            "modified": self.modified,
        }
        # Only serialize non-default values to keep files clean
        if self.direction != "down":
            d["direction"] = self.direction
        if self.chase_scope != "fixture":
            d["chase_scope"] = self.chase_scope
        if self.phase_offset_per_fixture:
            d["phase_offset_per_fixture"] = self.phase_offset_per_fixture
        if self.build_fraction != 0.7:
            d["build_fraction"] = self.build_fraction
        _write_spread_keys(self, d)
        return _write_ramp_keys(self, d)

    @classmethod
    def from_dict(cls, data: Dict) -> 'DimmerBlock':
        return cls(
            start_time=data.get("start_time", 0.0),
            end_time=data.get("end_time", 0.0),
            intensity=data.get("intensity", 255.0),
            strobe_speed=data.get("strobe_speed", 0.0),
            iris=data.get("iris", 255.0),
            effect_type=data.get("effect_type", "static"),
            effect_speed=data.get("effect_speed", "1"),
            direction=data.get("direction", "down"),
            chase_scope=data.get("chase_scope", "fixture"),
            phase_offset_per_fixture=data.get("phase_offset_per_fixture", False),
            build_fraction=data.get("build_fraction", 0.7),
            **spread_kwargs(data),
            modified=data.get("modified", False),
            **_ramp_kwargs(data),
        )


@dataclass
class ColourBlock:
    """Colour sublane block - controls color parameters."""
    start_time: float
    end_time: float
    color_mode: str = "RGB"  # "RGB", "CMY", "HSV", "Wheel"

    # RGB/CMY/RGBW values (0-255)
    red: float = 0.0
    green: float = 0.0
    blue: float = 0.0
    white: float = 0.0
    amber: float = 0.0
    cyan: float = 0.0
    magenta: float = 0.0
    yellow: float = 0.0
    uv: float = 0.0
    lime: float = 0.0

    # HSV values
    hue: float = 0.0  # 0-360
    saturation: float = 0.0  # 0-100
    value: float = 0.0  # 0-100

    # Color wheel
    color_wheel_position: int = 0  # Wheel position

    modified: bool = False  # True if user edited this block after riff insertion

    # Palette role (v1.5, decided 2026-07-15): the block's INTENT
    # ("primary", "accent", ...). The literal channel values above stay
    # authoritative for every consumer (playback, export, visualizer) -
    # the role is metadata that Song.apply_palette() and the morph
    # compile re-resolve into literals. "" = literal-only block.
    palette_role: str = ""

    # A look over the grid of the lane (v1.6b, effects/looks.py); "" = a
    # plain colour. It runs in the colour above and the second one (red,
    # green, blue; None: into dark), whose role is resolved like
    # palette_role.
    look: str = ""
    effect_speed: str = "1"
    second_color: Optional[List[float]] = None
    second_role: str = ""
    # Content of the looks "text" and "picture" (effects/content.py). The
    # picture itself is in here, scaled down: a PNG in base64. It fills the
    # grid, or fits into it whole, and stands still or drifts across.
    look_text: str = ""
    look_picture: str = ""
    look_fit: bool = False
    look_drift: bool = False

    # v1.7 edge ramps and crossfade flag (see DimmerBlock).
    ramp_in: float = 0.0
    ramp_out: float = 0.0
    crossfade: bool = False

    def to_dict(self) -> Dict:
        data = {
            "start_time": self.start_time,
            "end_time": self.end_time,
            "color_mode": self.color_mode,
            "red": self.red,
            "green": self.green,
            "blue": self.blue,
            "white": self.white,
            "amber": self.amber,
            "cyan": self.cyan,
            "magenta": self.magenta,
            "yellow": self.yellow,
            "uv": self.uv,
            "lime": self.lime,
            "hue": self.hue,
            "saturation": self.saturation,
            "value": self.value,
            "color_wheel_position": self.color_wheel_position,
            "modified": self.modified
        }
        if self.palette_role:
            data["palette_role"] = self.palette_role
        _write_look_keys(self, data)
        return _write_ramp_keys(self, data)

    @classmethod
    def from_dict(cls, data: Dict) -> 'ColourBlock':
        return cls(
            start_time=data.get("start_time", 0.0),
            end_time=data.get("end_time", 0.0),
            color_mode=data.get("color_mode", "RGB"),
            red=data.get("red", 0.0),
            green=data.get("green", 0.0),
            blue=data.get("blue", 0.0),
            white=data.get("white", 0.0),
            amber=data.get("amber", 0.0),
            cyan=data.get("cyan", 0.0),
            magenta=data.get("magenta", 0.0),
            yellow=data.get("yellow", 0.0),
            uv=data.get("uv", 0.0),
            lime=data.get("lime", 0.0),
            hue=data.get("hue", 0.0),
            saturation=data.get("saturation", 0.0),
            value=data.get("value", 0.0),
            color_wheel_position=data.get("color_wheel_position", 0),
            modified=data.get("modified", False),
            palette_role=data.get("palette_role", ""),
            **look_kwargs(data),
            **_ramp_kwargs(data),
        )


@dataclass
class MovementBlock:
    """Movement sublane block - controls pan, tilt, and positioning.

    Supports both static positioning and dynamic shape effects (circle, diamond, etc.).
    When effect_type is 'static', pan/tilt define the exact position.
    When effect_type is a shape, pan/tilt define the center, and the shape is traced
    within the bounds defined by pan_min/pan_max and tilt_min/tilt_max.
    """
    start_time: float
    end_time: float
    pan: float = 127.5  # 0-255 (center position for shapes, or static position)
    tilt: float = 127.5  # 0-255 (center position for shapes, or static position)
    pan_fine: float = 0.0  # Unused; kept so old files round-trip
    tilt_fine: float = 0.0  # Unused; kept so old files round-trip
    speed: float = 255.0  # Movement speed (DMX)

    # Effect type and speed (similar to DimmerBlock)
    effect_type: str = "static"  # "static", "circle", "diamond", "lissajous", "figure_8", "square", "triangle", "random", "bounce"
    effect_speed: str = "1"  # Speed multiplier: "1/4", "1/2", "1", "2", "4"

    # Boundary limits (hard limits the effect cannot exceed)
    pan_min: float = 0.0  # Minimum pan value (0-255)
    pan_max: float = 255.0  # Maximum pan value (0-255)
    tilt_min: float = 0.0  # Minimum tilt value (0-255)
    tilt_max: float = 255.0  # Maximum tilt value (0-255)

    # Amplitude (size of the effect within the bounds)
    pan_amplitude: float = 50.0  # How far pan moves from center (0-127.5)
    tilt_amplitude: float = 50.0  # How far tilt moves from center (0-127.5)

    # Lissajous-specific parameter
    lissajous_ratio: str = "1:2"  # Frequency ratio for lissajous curves: "1:2", "2:3", "3:4", "3:2", "4:3"

    # Phase offset for multi-fixture effects
    phase_offset_enabled: bool = False  # Enable phase offset between fixtures
    phase_offset_degrees: float = 0.0  # from one place to the next (0-360)
    # What the phase runs along, as in DimmerBlock (effects/spread.head_place)
    spread: str = "line"
    spread_mirror: bool = False
    spread_blocks: int = 1

    # Target spot for automatic pan/tilt calculation
    target_spot_name: Optional[str] = None  # Name of spot to point at (None = use manual pan/tilt)

    # Target plane for world-space movement (takes priority over target_spot_name)
    target_plane_name: Optional[str] = None  # Name of stage plane ("Floor", "Front", etc.)

    # Ad-hoc world-space aim point in stage coordinates (x, y, z metres)
    # - v1.5a focus geometry. Resolution priority: plane > spot > point
    # > manual pan/tilt. Unlike a named spot this needs no entry in
    # Configuration.spots (click-to-aim writes here); like a spot, the
    # per-fixture pan/tilt resolve from geometry at playback/export.
    target_point: Optional[List[float]] = None

    modified: bool = False  # True if user edited this block after riff insertion

    # v1.7: movement crossfades on overlap but has NO edge ramps
    # (docs/timeline-ramps-plan.md D3: a position has nothing to fade to).
    crossfade: bool = False

    def to_dict(self) -> Dict:
        d = {
            "start_time": self.start_time,
            "end_time": self.end_time,
            "pan": self.pan,
            "tilt": self.tilt,
            "pan_fine": self.pan_fine,
            "tilt_fine": self.tilt_fine,
            "speed": self.speed,
            "effect_type": self.effect_type,
            "effect_speed": self.effect_speed,
            "pan_min": self.pan_min,
            "pan_max": self.pan_max,
            "tilt_min": self.tilt_min,
            "tilt_max": self.tilt_max,
            "pan_amplitude": self.pan_amplitude,
            "tilt_amplitude": self.tilt_amplitude,
            "lissajous_ratio": self.lissajous_ratio,
            "phase_offset_enabled": self.phase_offset_enabled,
            "phase_offset_degrees": self.phase_offset_degrees,
            "target_spot_name": self.target_spot_name,
            "target_plane_name": self.target_plane_name,
            "target_point": (list(self.target_point)
                             if self.target_point else None),
            "modified": self.modified
        }
        _write_spread_keys(self, d)
        return _write_ramp_keys(self, d)

    @classmethod
    def from_dict(cls, data: Dict) -> 'MovementBlock':
        return cls(
            start_time=data.get("start_time", 0.0),
            end_time=data.get("end_time", 0.0),
            pan=data.get("pan", 127.5),
            tilt=data.get("tilt", 127.5),
            pan_fine=data.get("pan_fine", 0.0),
            tilt_fine=data.get("tilt_fine", 0.0),
            speed=data.get("speed", 255.0),
            effect_type=data.get("effect_type", "static"),
            effect_speed=data.get("effect_speed", "1"),
            pan_min=data.get("pan_min", 0.0),
            pan_max=data.get("pan_max", 255.0),
            tilt_min=data.get("tilt_min", 0.0),
            tilt_max=data.get("tilt_max", 255.0),
            pan_amplitude=data.get("pan_amplitude", 50.0),
            tilt_amplitude=data.get("tilt_amplitude", 50.0),
            lissajous_ratio=data.get("lissajous_ratio", "1:2"),
            phase_offset_enabled=data.get("phase_offset_enabled", False),
            phase_offset_degrees=data.get("phase_offset_degrees", 0.0),
            **spread_kwargs(data),
            target_spot_name=data.get("target_spot_name"),
            target_plane_name=data.get("target_plane_name"),
            target_point=(list(data["target_point"])
                          if data.get("target_point") else None),
            modified=data.get("modified", False),
            **_ramp_kwargs(data, ramps=False),
        )


@dataclass
class SpecialBlock:
    """Special sublane block - controls gobo, beam, and prism effects."""
    start_time: float
    end_time: float
    gobo_index: int = 0  # Gobo selection
    gobo_rotation: float = 0.0  # Gobo rotation speed/position
    focus: float = 127.5  # Beam focus (0-255)
    zoom: float = 127.5  # Beam zoom (0-255)
    prism_enabled: bool = False  # Prism on/off
    prism_rotation: float = 0.0  # Prism rotation speed
    modified: bool = False  # True if user edited this block after riff insertion

    def to_dict(self) -> Dict:
        return {
            "start_time": self.start_time,
            "end_time": self.end_time,
            "gobo_index": self.gobo_index,
            "gobo_rotation": self.gobo_rotation,
            "focus": self.focus,
            "zoom": self.zoom,
            "prism_enabled": self.prism_enabled,
            "prism_rotation": self.prism_rotation,
            "modified": self.modified
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'SpecialBlock':
        return cls(
            start_time=data.get("start_time", 0.0),
            end_time=data.get("end_time", 0.0),
            gobo_index=data.get("gobo_index", 0),
            gobo_rotation=data.get("gobo_rotation", 0.0),
            focus=data.get("focus", 127.5),
            zoom=data.get("zoom", 127.5),
            prism_enabled=data.get("prism_enabled", False),
            prism_rotation=data.get("prism_rotation", 0.0),
            modified=data.get("modified", False)
        )


# =============================================================================
# RIFF SYSTEM - Beat-based reusable effect patterns
# =============================================================================

@dataclass
class RiffDimmerBlock:
    """Dimmer block within a riff - timing is in beats, not seconds."""
    start_beat: float  # e.g., 0.0 = start of riff
    end_beat: float    # e.g., 4.0 = ends at beat 4

    # Parameters (same as DimmerBlock)
    intensity: float = 255.0
    strobe_speed: float = 0.0
    iris: float = 255.0
    effect_type: str = "static"
    effect_speed: str = "1"
    direction: str = "down"
    chase_scope: str = "fixture"
    phase_offset_per_fixture: bool = False
    build_fraction: float = 0.7
    spread: str = "line"
    spread_mirror: bool = False
    spread_blocks: int = 1
    # v1.7 edge ramps in BEATS (riffs are beat-native, plan D1);
    # Riff.to_light_block converts through the song's tempo map.
    ramp_in_beats: float = 0.0
    ramp_out_beats: float = 0.0
    crossfade: bool = False

    def to_dict(self) -> Dict:
        data = {
            "start_beat": self.start_beat,
            "end_beat": self.end_beat,
            "intensity": self.intensity,
            "strobe_speed": self.strobe_speed,
            "iris": self.iris,
            "effect_type": self.effect_type,
            "effect_speed": self.effect_speed
        }
        # Only non-default values, as in DimmerBlock
        if self.direction != "down":
            data["direction"] = self.direction
        if self.chase_scope != "fixture":
            data["chase_scope"] = self.chase_scope
        if self.phase_offset_per_fixture:
            data["phase_offset_per_fixture"] = self.phase_offset_per_fixture
        if self.build_fraction != 0.7:
            data["build_fraction"] = self.build_fraction
        _write_spread_keys(self, data)
        return _write_ramp_keys(self, data, beats=True)

    @classmethod
    def from_dict(cls, data: Dict) -> 'RiffDimmerBlock':
        return cls(
            start_beat=data.get("start_beat", 0.0),
            end_beat=data.get("end_beat", 0.0),
            intensity=data.get("intensity", 255.0),
            strobe_speed=data.get("strobe_speed", 0.0),
            iris=data.get("iris", 255.0),
            effect_type=data.get("effect_type", "static"),
            effect_speed=data.get("effect_speed", "1"),
            direction=data.get("direction", "down"),
            chase_scope=data.get("chase_scope", "fixture"),
            phase_offset_per_fixture=data.get("phase_offset_per_fixture", False),
            build_fraction=data.get("build_fraction", 0.7),
            **spread_kwargs(data),
            **_ramp_kwargs(data, beats=True)
        )


@dataclass
class RiffColourBlock:
    """Colour block within a riff - timing is in beats."""
    start_beat: float
    end_beat: float

    # Parameters (same as ColourBlock)
    color_mode: str = "RGB"
    red: float = 255.0
    green: float = 255.0
    blue: float = 255.0
    white: float = 0.0
    amber: float = 0.0
    cyan: float = 0.0
    magenta: float = 0.0
    yellow: float = 0.0
    uv: float = 0.0
    lime: float = 0.0
    hue: float = 0.0
    saturation: float = 0.0
    value: float = 0.0
    color_wheel_position: int = 0
    palette_role: str = ""
    look: str = ""              # see ColourBlock
    effect_speed: str = "1"
    second_color: Optional[List[float]] = None
    second_role: str = ""
    look_text: str = ""
    look_picture: str = ""
    look_fit: bool = False
    look_drift: bool = False
    # v1.7 edge ramps in beats (see RiffDimmerBlock).
    ramp_in_beats: float = 0.0
    ramp_out_beats: float = 0.0
    crossfade: bool = False

    def to_dict(self) -> Dict:
        data = {
            "start_beat": self.start_beat,
            "end_beat": self.end_beat,
            "color_mode": self.color_mode,
            "red": self.red,
            "green": self.green,
            "blue": self.blue,
            "white": self.white,
            "amber": self.amber,
            "cyan": self.cyan,
            "magenta": self.magenta,
            "yellow": self.yellow,
            "uv": self.uv,
            "lime": self.lime,
            "hue": self.hue,
            "saturation": self.saturation,
            "value": self.value,
            "color_wheel_position": self.color_wheel_position
        }
        if self.palette_role:
            data["palette_role"] = self.palette_role
        _write_look_keys(self, data)
        return _write_ramp_keys(self, data, beats=True)

    @classmethod
    def from_dict(cls, data: Dict) -> 'RiffColourBlock':
        return cls(
            start_beat=data.get("start_beat", 0.0),
            end_beat=data.get("end_beat", 0.0),
            color_mode=data.get("color_mode", "RGB"),
            red=data.get("red", 255.0),
            green=data.get("green", 255.0),
            blue=data.get("blue", 255.0),
            white=data.get("white", 0.0),
            amber=data.get("amber", 0.0),
            cyan=data.get("cyan", 0.0),
            magenta=data.get("magenta", 0.0),
            yellow=data.get("yellow", 0.0),
            uv=data.get("uv", 0.0),
            lime=data.get("lime", 0.0),
            hue=data.get("hue", 0.0),
            saturation=data.get("saturation", 0.0),
            value=data.get("value", 0.0),
            color_wheel_position=data.get("color_wheel_position", 0),
            palette_role=data.get("palette_role", ""),
            **look_kwargs(data),
            **_ramp_kwargs(data, beats=True)
        )


@dataclass
class RiffMovementBlock:
    """Movement block within a riff - timing is in beats."""
    start_beat: float
    end_beat: float

    # Parameters (same as MovementBlock)
    pan: float = 127.5
    tilt: float = 127.5
    pan_fine: float = 0.0
    tilt_fine: float = 0.0
    speed: float = 255.0
    effect_type: str = "static"
    effect_speed: str = "1"
    pan_min: float = 0.0
    pan_max: float = 255.0
    tilt_min: float = 0.0
    tilt_max: float = 255.0
    pan_amplitude: float = 50.0
    tilt_amplitude: float = 50.0
    lissajous_ratio: str = "1:2"
    phase_offset_enabled: bool = False
    phase_offset_degrees: float = 0.0
    spread: str = "line"
    spread_mirror: bool = False
    spread_blocks: int = 1
    target_spot_name: Optional[str] = None
    target_plane_name: Optional[str] = None
    target_point: Optional[List[float]] = None
    crossfade: bool = False  # v1.7: crossfade only, no edge ramps

    def to_dict(self) -> Dict:
        data = {
            "start_beat": self.start_beat,
            "end_beat": self.end_beat,
            "pan": self.pan,
            "tilt": self.tilt,
            "pan_fine": self.pan_fine,
            "tilt_fine": self.tilt_fine,
            "speed": self.speed,
            "effect_type": self.effect_type,
            "effect_speed": self.effect_speed,
            "pan_min": self.pan_min,
            "pan_max": self.pan_max,
            "tilt_min": self.tilt_min,
            "tilt_max": self.tilt_max,
            "pan_amplitude": self.pan_amplitude,
            "tilt_amplitude": self.tilt_amplitude,
            "lissajous_ratio": self.lissajous_ratio,
            "phase_offset_enabled": self.phase_offset_enabled,
            "phase_offset_degrees": self.phase_offset_degrees
        }
        if self.target_spot_name:
            data["target_spot_name"] = self.target_spot_name
        if self.target_plane_name:
            data["target_plane_name"] = self.target_plane_name
        if self.target_point:
            data["target_point"] = list(self.target_point)
        _write_spread_keys(self, data)
        return _write_ramp_keys(self, data, beats=True)

    @classmethod
    def from_dict(cls, data: Dict) -> 'RiffMovementBlock':
        return cls(
            start_beat=data.get("start_beat", 0.0),
            end_beat=data.get("end_beat", 0.0),
            pan=data.get("pan", 127.5),
            tilt=data.get("tilt", 127.5),
            pan_fine=data.get("pan_fine", 0.0),
            tilt_fine=data.get("tilt_fine", 0.0),
            speed=data.get("speed", 255.0),
            effect_type=data.get("effect_type", "static"),
            effect_speed=data.get("effect_speed", "1"),
            pan_min=data.get("pan_min", 0.0),
            pan_max=data.get("pan_max", 255.0),
            tilt_min=data.get("tilt_min", 0.0),
            tilt_max=data.get("tilt_max", 255.0),
            pan_amplitude=data.get("pan_amplitude", 50.0),
            tilt_amplitude=data.get("tilt_amplitude", 50.0),
            lissajous_ratio=data.get("lissajous_ratio", "1:2"),
            phase_offset_enabled=data.get("phase_offset_enabled", False),
            phase_offset_degrees=data.get("phase_offset_degrees", 0.0),
            **spread_kwargs(data),
            target_spot_name=data.get("target_spot_name"),
            target_plane_name=data.get("target_plane_name"),
            target_point=(list(data["target_point"])
                          if data.get("target_point") else None),
            **_ramp_kwargs(data, ramps=False, beats=True)
        )


@dataclass
class RiffSpecialBlock:
    """Special block within a riff - timing is in beats."""
    start_beat: float
    end_beat: float

    # Parameters (same as SpecialBlock)
    gobo_index: int = 0
    gobo_rotation: float = 0.0
    focus: float = 127.5
    zoom: float = 127.5
    prism_enabled: bool = False
    prism_rotation: float = 0.0

    def to_dict(self) -> Dict:
        return {
            "start_beat": self.start_beat,
            "end_beat": self.end_beat,
            "gobo_index": self.gobo_index,
            "gobo_rotation": self.gobo_rotation,
            "focus": self.focus,
            "zoom": self.zoom,
            "prism_enabled": self.prism_enabled,
            "prism_rotation": self.prism_rotation
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'RiffSpecialBlock':
        return cls(
            start_beat=data.get("start_beat", 0.0),
            end_beat=data.get("end_beat", 0.0),
            gobo_index=data.get("gobo_index", 0),
            gobo_rotation=data.get("gobo_rotation", 0.0),
            focus=data.get("focus", 127.5),
            zoom=data.get("zoom", 127.5),
            prism_enabled=data.get("prism_enabled", False),
            prism_rotation=data.get("prism_rotation", 0.0)
        )


@dataclass
class Scene:
    """A whole-rig look that spans multiple fixture groups.

    Unlike a :class:`Riff` (a per-group, beat-based pattern applied to the
    current selection), a Scene is a static full-rig snapshot across
    several groups, not tied to any single selection. Scenes are
    predefined and populated later; this is the data shell plus JSON
    round-trip, no engine resolve yet.
    """
    name: str
    category: str = "general"
    description: str = ""
    # Optional display swatch hex (e.g. "#F0562E"); empty means no chip.
    color: str = ""
    # The fixture groups this look spans.
    groups: List[str] = field(default_factory=list)
    # Optional mover aims: group name -> position id in the Live
    # POSITION pool's namespace ("mark:<spot>", "preset:centre",
    # "preset:cross", ...). Staging the scene also aims those groups'
    # movers (2026-07-17); an explicit user-held position on a group
    # still wins, and the aim releases with the scene.
    positions: Dict[str, str] = field(default_factory=dict)
    # Metadata.
    tags: List[str] = field(default_factory=list)
    author: str = ""
    version: str = "1.0"

    def to_dict(self) -> Dict:
        """Serialize to dictionary for JSON storage."""
        return {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "color": self.color,
            "groups": self.groups,
            # Only when set - pre-aim scene files stay stable.
            **({"positions": self.positions} if self.positions else {}),
            "tags": self.tags,
            "author": self.author,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'Scene':
        """Deserialize from dictionary."""
        return cls(
            name=data.get("name", ""),
            category=data.get("category", "general"),
            description=data.get("description", ""),
            color=data.get("color", ""),
            groups=data.get("groups", []),
            positions=data.get("positions", {}) or {},
            tags=data.get("tags", []),
            author=data.get("author", ""),
            version=data.get("version", "1.0"),
        )


@dataclass
class Riff:
    """A reusable pattern of sublane blocks measured in beats."""
    name: str
    category: str = "general"
    description: str = ""

    length_beats: float = 4.0
    signature: str = "4/4"

    # Fixture compatibility - empty list means universal
    fixture_types: List[str] = field(default_factory=list)

    # Content - empty lists mean "no effect on this sublane"
    dimmer_blocks: List[RiffDimmerBlock] = field(default_factory=list)
    colour_blocks: List[RiffColourBlock] = field(default_factory=list)
    movement_blocks: List[RiffMovementBlock] = field(default_factory=list)
    special_blocks: List[RiffSpecialBlock] = field(default_factory=list)

    # Metadata
    tags: List[str] = field(default_factory=list)
    author: str = ""
    version: str = "1.0"

    def to_dict(self) -> Dict:
        """Serialize to dictionary for JSON storage."""
        return {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "length_beats": self.length_beats,
            "signature": self.signature,
            "fixture_types": self.fixture_types,
            "dimmer_blocks": [b.to_dict() for b in self.dimmer_blocks],
            "colour_blocks": [b.to_dict() for b in self.colour_blocks],
            "movement_blocks": [b.to_dict() for b in self.movement_blocks],
            "special_blocks": [b.to_dict() for b in self.special_blocks],
            "tags": self.tags,
            "author": self.author,
            "version": self.version
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'Riff':
        """Deserialize from dictionary."""
        riff = cls(
            name=data.get("name", ""),
            category=data.get("category", "general"),
            description=data.get("description", ""),
            length_beats=data.get("length_beats", 4.0),
            signature=data.get("signature", "4/4"),
            fixture_types=data.get("fixture_types", []),
            tags=data.get("tags", []),
            author=data.get("author", ""),
            version=data.get("version", "1.0")
        )

        # Load sublane blocks
        riff.dimmer_blocks = [
            RiffDimmerBlock.from_dict(b) for b in data.get("dimmer_blocks", [])
        ]
        riff.colour_blocks = [
            RiffColourBlock.from_dict(b) for b in data.get("colour_blocks", [])
        ]
        riff.movement_blocks = [
            RiffMovementBlock.from_dict(b) for b in data.get("movement_blocks", [])
        ]
        riff.special_blocks = [
            RiffSpecialBlock.from_dict(b) for b in data.get("special_blocks", [])
        ]

        return riff

    def is_compatible_with(self, fixture_group: 'FixtureGroup') -> tuple:
        """Check if riff can be used with fixture group.

        Compatibility is checked at the :class:`Chassis` level — both
        the riff's required ``fixture_types`` and the group's fixtures
        are normalised to Chassis enum values before intersecting.

        ``fixture_types`` entries may be either:
        - Legacy 6-string types (``"MH"``, ``"PAR"``, ``"BAR"``,
          ``"PIXELBAR"``, ``"SUNSTRIP"``, ``"WASH"``) — for backward
          compatibility with existing riff JSON.
        - :class:`Chassis` enum names (``"moving_yoke"``, ``"par"``,
          ``"bar"``, ``"panel"``, ``"scanner"``, ``"effect"``,
          ``"particle"``, ``"laser"``, ``"other"``) — for new riffs
          targeting capability archetypes the legacy enum can't express.
        Case-insensitive on both sides.

        Returns:
            tuple: (is_compatible: bool, reason_if_not: str)
        """
        # Universal riffs are compatible with everything
        if not self.fixture_types:
            return (True, "")

        if fixture_group.fixtures:
            from utils.fixture_capabilities import Chassis, chassis_from_legacy_type

            group_chassis = {
                chassis_from_legacy_type(f.type) for f in fixture_group.fixtures
            }
            required: set = set()
            for entry in self.fixture_types:
                if not entry:
                    continue
                try:
                    required.add(Chassis(entry.lower()))
                except ValueError:
                    required.add(chassis_from_legacy_type(entry))

            if group_chassis & required:
                return (True, "")
            return (False, f"Requires fixture types: {', '.join(self.fixture_types)}")

        return (False, "No fixtures in group")

    def to_light_block(self, start_time: float, song_structure) -> 'LightBlock':
        """Convert riff to absolute-timed LightBlock.

        Uses song_structure.get_bpm_at_time() for each beat to handle
        BPM transitions correctly. The riff "stretches" to match the grid.

        Args:
            start_time: Absolute time in seconds where riff starts
            song_structure: SongStructure object with get_bpm_at_time() method

        Returns:
            LightBlock with absolute timing
        """
        def beat_to_time(beat_offset: float) -> float:
            """Convert a beat offset from riff start to absolute time.

            For efficiency, check if BPM is constant first.
            If not, sample at quarter-beat intervals for accuracy.
            """
            if beat_offset <= 0:
                return start_time

            # Check if BPM is constant across the riff duration
            # (optimization for the common case)
            start_bpm = song_structure.get_bpm_at_time(start_time)
            # Estimate end time assuming constant BPM
            estimated_end = start_time + (self.length_beats * 60.0 / start_bpm)
            end_bpm = song_structure.get_bpm_at_time(estimated_end)

            if abs(start_bpm - end_bpm) < 0.01:
                # BPM is constant, use simple calculation
                seconds_per_beat = 60.0 / start_bpm
                return start_time + (beat_offset * seconds_per_beat)

            # BPM varies - sample at quarter-beat intervals
            current_time = start_time
            remaining_beats = beat_offset
            sample_size = 0.25  # Quarter-beat samples for accuracy

            while remaining_beats > 0:
                bpm = song_structure.get_bpm_at_time(current_time)
                seconds_per_beat = 60.0 / bpm

                beats_this_sample = min(remaining_beats, sample_size)
                time_this_sample = beats_this_sample * seconds_per_beat

                current_time += time_this_sample
                remaining_beats -= beats_this_sample

            return current_time

        def ramp_seconds(rb) -> Dict:
            """The riff block's beat ramps as seconds through the same
            tempo map as its edges: ramp in = time(start + beats) -
            time(start), ramp out = time(end) - time(end - beats)."""
            kwargs = {"crossfade": rb.crossfade}
            if not hasattr(rb, "ramp_in_beats"):
                return kwargs
            ramp_in = ramp_out = 0.0
            if rb.ramp_in_beats > 0:
                ramp_in = (beat_to_time(rb.start_beat + rb.ramp_in_beats)
                           - beat_to_time(rb.start_beat))
            if rb.ramp_out_beats > 0:
                ramp_out = (beat_to_time(rb.end_beat)
                            - beat_to_time(rb.end_beat - rb.ramp_out_beats))
            kwargs["ramp_in"] = max(0.0, ramp_in)
            kwargs["ramp_out"] = max(0.0, ramp_out)
            return kwargs

        # Convert dimmer blocks
        dimmer_blocks = []
        for rb in self.dimmer_blocks:
            dimmer_blocks.append(DimmerBlock(
                start_time=beat_to_time(rb.start_beat),
                end_time=beat_to_time(rb.end_beat),
                intensity=rb.intensity,
                strobe_speed=rb.strobe_speed,
                iris=rb.iris,
                effect_type=rb.effect_type,
                effect_speed=rb.effect_speed,
                direction=rb.direction,
                chase_scope=rb.chase_scope,
                phase_offset_per_fixture=rb.phase_offset_per_fixture,
                build_fraction=rb.build_fraction,
                **spread_kwargs(rb),
                modified=False,
                **ramp_seconds(rb),
            ))

        # Convert colour blocks
        colour_blocks = []
        for rb in self.colour_blocks:
            colour_blocks.append(ColourBlock(
                start_time=beat_to_time(rb.start_beat),
                end_time=beat_to_time(rb.end_beat),
                color_mode=rb.color_mode,
                red=rb.red,
                green=rb.green,
                blue=rb.blue,
                white=rb.white,
                amber=rb.amber,
                cyan=rb.cyan,
                magenta=rb.magenta,
                yellow=rb.yellow,
                uv=rb.uv,
                lime=rb.lime,
                hue=rb.hue,
                saturation=rb.saturation,
                value=rb.value,
                color_wheel_position=rb.color_wheel_position,
                palette_role=rb.palette_role,
                **look_kwargs(rb),
                modified=False,
                **ramp_seconds(rb),
            ))

        # Convert movement blocks
        movement_blocks = []
        for rb in self.movement_blocks:
            movement_blocks.append(MovementBlock(
                start_time=beat_to_time(rb.start_beat),
                end_time=beat_to_time(rb.end_beat),
                pan=rb.pan,
                tilt=rb.tilt,
                pan_fine=rb.pan_fine,
                tilt_fine=rb.tilt_fine,
                speed=rb.speed,
                effect_type=rb.effect_type,
                effect_speed=rb.effect_speed,
                pan_min=rb.pan_min,
                pan_max=rb.pan_max,
                tilt_min=rb.tilt_min,
                tilt_max=rb.tilt_max,
                pan_amplitude=rb.pan_amplitude,
                tilt_amplitude=rb.tilt_amplitude,
                lissajous_ratio=rb.lissajous_ratio,
                phase_offset_enabled=rb.phase_offset_enabled,
                phase_offset_degrees=rb.phase_offset_degrees,
                **spread_kwargs(rb),
                target_spot_name=rb.target_spot_name,
                target_plane_name=rb.target_plane_name,
                target_point=(list(rb.target_point)
                              if rb.target_point else None),
                modified=False,
                **ramp_seconds(rb),
            ))

        # Convert special blocks
        special_blocks = []
        for rb in self.special_blocks:
            special_blocks.append(SpecialBlock(
                start_time=beat_to_time(rb.start_beat),
                end_time=beat_to_time(rb.end_beat),
                gobo_index=rb.gobo_index,
                gobo_rotation=rb.gobo_rotation,
                focus=rb.focus,
                zoom=rb.zoom,
                prism_enabled=rb.prism_enabled,
                prism_rotation=rb.prism_rotation,
                modified=False
            ))

        return LightBlock(
            start_time=start_time,
            end_time=beat_to_time(self.length_beats),
            effect_name=f"riff:{self.name}",
            modified=False,
            dimmer_blocks=dimmer_blocks,
            colour_blocks=colour_blocks,
            movement_blocks=movement_blocks,
            special_blocks=special_blocks,
            riff_source=f"{self.category}/{self.name}",
            riff_version=self.version
        )


@dataclass
class ShowEffect:
    show_part: str
    fixture_group: str
    effect: str
    speed: str
    color: str
    intensity: int = 200
    spot: str = ""

@dataclass
class ShowPart:
    name: str
    color: str
    signature: str
    bpm: float
    num_bars: int
    transition: str
    # Runtime fields (calculated, not stored)
    start_time: float = 0.0
    duration: float = 0.0


@dataclass
class LightBlock:
    """Represents an effect block (envelope) on a light lane timeline with sublanes.

    The LightBlock acts as an envelope containing sublane blocks.
    Start/end times are automatically adjusted based on sublane block extents.
    """
    start_time: float      # In seconds (envelope start)
    end_time: float        # In seconds (envelope end)
    effect_name: str       # "module.function" e.g., "bars.static"
    modified: bool = False  # True if sublanes modified beyond original effect

    # Sublane blocks - now supports MULTIPLE blocks per sublane type
    dimmer_blocks: List[DimmerBlock] = field(default_factory=list)
    colour_blocks: List[ColourBlock] = field(default_factory=list)
    movement_blocks: List[MovementBlock] = field(default_factory=list)
    special_blocks: List[SpecialBlock] = field(default_factory=list)

    # Riff tracking - identifies if this block came from a riff
    riff_source: Optional[str] = None      # e.g., "builds/strobe_build_4bar"
    riff_version: Optional[str] = None     # e.g., "1.0"

    # User-defined name for the effect block
    name: Optional[str] = None  # Custom name set by user (displays as "base" if None)

    # Morph provenance (v1.5b, design doc 5.3): "" = authored in the
    # editor; "morphed:<edge_id>" = written by a morph compile;
    # "hand_edited" = a morphed block the editor touched afterwards.
    # Re-morph uses this to list exactly what a replace will destroy.
    provenance: str = ""

    def get_duration(self) -> float:
        """Calculate duration from start and end times."""
        return self.end_time - self.start_time

    def update_envelope_bounds(self):
        """Update envelope start/end times based on sublane block extents."""
        # Collect all sublane blocks from all lists
        all_blocks = (
            self.dimmer_blocks +
            self.colour_blocks +
            self.movement_blocks +
            self.special_blocks
        )

        if all_blocks:
            self.start_time = min(b.start_time for b in all_blocks)
            self.end_time = max(b.end_time for b in all_blocks)

    def to_dict(self) -> Dict:
        return {
            "start_time": self.start_time,
            "end_time": self.end_time,
            "effect_name": self.effect_name,
            "modified": self.modified,
            "dimmer_blocks": [b.to_dict() for b in self.dimmer_blocks],
            "colour_blocks": [b.to_dict() for b in self.colour_blocks],
            "movement_blocks": [b.to_dict() for b in self.movement_blocks],
            "special_blocks": [b.to_dict() for b in self.special_blocks],
            # Riff tracking
            "riff_source": self.riff_source,
            "riff_version": self.riff_version,
            # User-defined name
            "name": self.name,
            # Morph provenance (only when set - keeps old files stable)
            **({"provenance": self.provenance} if self.provenance else {}),
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'LightBlock':
        # Handle both new format and legacy format
        start_time = data.get("start_time", 0.0)
        end_time = data.get("end_time")

        # Legacy: blocks written before end_time existed carry a duration
        # instead (the field itself is gone since v1.5.6). Not a schema
        # step: the effect clipboard and song YAML import come here too.
        if end_time is None:
            duration = data.get("duration", 4.0)
            end_time = start_time + duration

        block = cls(
            start_time=start_time,
            end_time=end_time,
            effect_name=data.get("effect_name", ""),
            modified=data.get("modified", False),
            riff_source=data.get("riff_source"),
            riff_version=data.get("riff_version"),
            name=data.get("name"),
            provenance=data.get("provenance", ""),
        )

        # Load sublane blocks - handle both new list format and old single-block format
        # New format: dimmer_blocks (list)
        if data.get("dimmer_blocks"):
            block.dimmer_blocks = [DimmerBlock.from_dict(b) for b in data["dimmer_blocks"]]
        # Old format: dimmer_block (single) - migrate to list
        elif data.get("dimmer_block"):
            block.dimmer_blocks = [DimmerBlock.from_dict(data["dimmer_block"])]

        if data.get("colour_blocks"):
            block.colour_blocks = [ColourBlock.from_dict(b) for b in data["colour_blocks"]]
        elif data.get("colour_block"):
            block.colour_blocks = [ColourBlock.from_dict(data["colour_block"])]

        if data.get("movement_blocks"):
            block.movement_blocks = [MovementBlock.from_dict(b) for b in data["movement_blocks"]]
        elif data.get("movement_block"):
            block.movement_blocks = [MovementBlock.from_dict(data["movement_block"])]

        if data.get("special_blocks"):
            block.special_blocks = [SpecialBlock.from_dict(b) for b in data["special_blocks"]]
        elif data.get("special_block"):
            block.special_blocks = [SpecialBlock.from_dict(data["special_block"])]

        return block


def retarget_spot(light_blocks, old_name: str, new_name: str) -> None:
    """Movement blocks aiming at mark ``old_name`` aim at ``new_name``."""
    for light_block in light_blocks:
        for block in light_block.movement_blocks:
            if block.target_spot_name == old_name:
                block.target_spot_name = new_name


def audible_lanes(lanes) -> list:
    """The lanes that drive fixtures: every lane that is not muted, or
    only the soloed ones once a lane is soloed. MUTE wins over SOLO."""
    lanes = list(lanes)
    solo = any(lane.solo for lane in lanes)
    return [lane for lane in lanes
            if not lane.muted and (lane.solo or not solo)]


@dataclass
class LightLane:
    """Represents a lane controlling fixture targets on the timeline"""
    name: str
    fixture_targets: List[str] = field(default_factory=list)
    muted: bool = False
    solo: bool = False
    light_blocks: List[LightBlock] = field(default_factory=list)
    # Stable identity (v1.5 morphing): plans key edges by lane_id so a
    # renamed lane keeps its routing. Assigned on creation / first load;
    # never shown in the UI.
    lane_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def fixture_group(self) -> str:
        """Backward compatibility: returns first target or empty string."""
        return self.fixture_targets[0] if self.fixture_targets else ""

    @fixture_group.setter
    def fixture_group(self, value: str):
        """Backward compatibility: sets single target."""
        self.fixture_targets = [value] if value else []

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "lane_id": self.lane_id,
            "fixture_targets": self.fixture_targets,
            "muted": self.muted,
            "solo": self.solo,
            "light_blocks": [block.to_dict() for block in self.light_blocks]
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'LightLane':
        lane = cls(
            name=data.get("name", ""),
            muted=data.get("muted", False),
            solo=data.get("solo", False)
        )
        # Lanes from before v1.5 get an id on first load; it persists on
        # the next save.
        lane.lane_id = data.get("lane_id") or lane.lane_id
        # Migration: handle old fixture_group format
        if "fixture_targets" in data:
            lane.fixture_targets = data["fixture_targets"]
        elif "fixture_group" in data:
            old_group = data.get("fixture_group", "")
            lane.fixture_targets = [old_group] if old_group else []

        for block_data in data.get("light_blocks", []):
            lane.light_blocks.append(LightBlock.from_dict(block_data))
        return lane


@dataclass
class TimelineData:
    """Timeline-specific data for a show"""
    lanes: List[LightLane] = field(default_factory=list)
    audio_file_path: Optional[str] = None

    def to_dict(self) -> Dict:
        return {
            "lanes": [lane.to_dict() for lane in self.lanes],
            "audio_file_path": self.audio_file_path
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'TimelineData':
        timeline = cls(
            audio_file_path=data.get("audio_file_path")
        )
        for lane_data in data.get("lanes", []):
            timeline.lanes.append(LightLane.from_dict(lane_data))
        return timeline


@dataclass
class Song:
    """A single song: parts, effects, timeline data, audio.

    Formerly ``Show``. Since the setlist rework, a "show" is the whole
    evening (see :class:`Setlist`); the parts + BPM + audio unit is a Song.
    """
    name: str
    parts: List[ShowPart] = field(default_factory=list)
    effects: List[ShowEffect] = field(default_factory=list)  # Keep for backwards compatibility
    timeline_data: Optional[TimelineData] = None  # NEW: Timeline representation
    trigger_device: str = ""    # MIDI input profile name (e.g. "Akai APC Mini mk2"), empty = no trigger
    trigger_channel: int = -1   # MIDI channel number (-1 = no trigger)
    # Palette (v1.5): role -> (r, g, b) 0-255. Colour blocks carrying a
    # palette_role are re-resolved by apply_palette(); blocks without a
    # role are untouched literals. Empty dict = no palette defined.
    palette: Dict[str, List[int]] = field(default_factory=dict)
    # Morph lineage (v1.5b, design doc 5.3): set by the morph compile on
    # songs it writes - source show hash, plan hash, config hashes, app
    # version, timestamp. Empty dict = not a morphed song.
    lineage: Dict[str, str] = field(default_factory=dict)
    # Cached per-section audio metrics (v1.5b, design doc 5.7): every
    # SectionAnalysis scalar + the 32-float flux envelope, keyed by an
    # audio content hash - lets the morph's autogen regeneration run
    # without the audio file. utils/morph/analysis_cache.py owns the
    # shape. Empty dict = never analyzed.
    analysis_cache: Dict = field(default_factory=dict)
    # Lock (v1.5): a finished song refuses timeline/structure edits in
    # the UI until unlocked. Playback, export, morphing and the setlist
    # are untouched - the lock is an editor fence, not a data seal.
    locked: bool = False

    def apply_palette(self) -> int:
        """Re-resolve every role-tagged colour block against ``palette``.

        Only the RGB literals are rewritten (the role stays); blocks
        whose role is not in the palette are left alone. Returns the
        number of blocks updated. Consumers (playback, export,
        visualizer) keep reading literals - this is the realization
        boundary the v1.5 design demands."""
        updated = 0
        if not self.timeline_data:
            return updated
        blocks = [cb for lane in self.timeline_data.lanes
                  for block in lane.light_blocks for cb in block.colour_blocks]
        # Playback reads them on its own thread.
        with TIMELINE_EDIT_LOCK:
            for cb in blocks:
                first = cb.palette_role and self.palette.get(cb.palette_role)
                second = cb.second_role and self.palette.get(cb.second_role)
                if first:
                    cb.red, cb.green, cb.blue = (
                        float(first[0]), float(first[1]), float(first[2]))
                if second:
                    cb.second_color = [float(v) for v in second[:3]]
                updated += bool(first or second)
        return updated

    def to_dict(self) -> Dict:
        """Serialize this song's contents (excludes `name`; that's the key in
        Configuration.songs). For a standalone song file, include the name
        at the caller: ``{'name': song.name, **song.to_dict()}``."""
        data = {
            'parts': [
                {k: v for k, v in asdict(part).items() if k not in ('start_time', 'duration')}
                for part in self.parts
            ],
            'effects': [asdict(effect) for effect in self.effects],
            'timeline_data': self.timeline_data.to_dict() if self.timeline_data else None,
            'trigger_device': self.trigger_device if self.trigger_device else None,
            'trigger_channel': self.trigger_channel if self.trigger_channel >= 0 else None,
        }
        if self.palette:
            data['palette'] = {role: list(rgb)
                               for role, rgb in self.palette.items()}
        if self.lineage:
            data['lineage'] = dict(self.lineage)
        if self.analysis_cache:
            data['analysis_cache'] = dict(self.analysis_cache)
        if self.locked:
            data['locked'] = True
        return data

    @classmethod
    def from_dict(cls, name: str, data: Dict) -> 'Song':
        """Deserialize a song. `name` is supplied externally (usually the
        mapping key in Configuration.songs, or the `name:` field of a
        standalone song YAML)."""
        parts = [
            ShowPart(
                name=p['name'],
                color=p['color'],
                signature=p['signature'],
                bpm=p['bpm'],
                num_bars=p['num_bars'],
                transition=p['transition'],
            )
            for p in data.get('parts', [])
        ]
        effects = [
            ShowEffect(
                show_part=e['show_part'],
                fixture_group=e['fixture_group'],
                effect=e['effect'],
                speed=e['speed'],
                color=e['color'],
                intensity=e['intensity'],
                spot=e['spot'],
            )
            for e in data.get('effects', [])
        ]
        timeline_data = (
            TimelineData.from_dict(data['timeline_data'])
            if data.get('timeline_data') else None
        )
        return cls(
            name=name,
            parts=parts,
            effects=effects,
            timeline_data=timeline_data,
            palette={role: list(rgb) for role, rgb
                     in (data.get('palette') or {}).items()},
            lineage=dict(data.get('lineage') or {}),
            analysis_cache=dict(data.get('analysis_cache') or {}),
            locked=bool(data.get('locked', False)),
            trigger_device=data.get('trigger_device', '') or '',
            trigger_channel=(
                data.get('trigger_channel', -1)
                if data.get('trigger_channel') is not None else -1
            ),
        )


@dataclass
class SongTrigger:
    """How a setlist entry's song starts.

    Modes: "manual" (operator hits go), "midi_pc" (MIDI program change,
    ``value`` = program number), "midi_note" (``value`` = note number),
    "mtc" / "smpte" (chase to ``timecode``, e.g. "00:14:32:00"), and
    "follow" (chains automatically after the previous song's pause look).
    The engine that listens arrives in slices: SMPTE/LTC with v1.4,
    the rest (MIDI, MTC, follow) with v1.8; until then this is stored
    and edited data only.
    """
    mode: str = "manual"   # "manual" | "midi_pc" | "midi_note" | "mtc" | "smpte" | "follow"
    value: int = 0         # program / note number (midi_pc, midi_note)
    channel: int = 1       # MIDI channel (1-16)
    timecode: str = ""     # "HH:MM:SS:FF" start time for mtc/smpte

    def to_dict(self) -> Dict:
        return {
            "mode": self.mode,
            "value": self.value,
            "channel": self.channel,
            "timecode": self.timecode,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'SongTrigger':
        return cls(
            mode=data.get("mode", "manual"),
            value=data.get("value", 0),
            channel=data.get("channel", 1),
            timecode=data.get("timecode", ""),
        )


@dataclass
class PauseLook:
    """The look on stage between two setlist songs.

    Modes: "blackout", "warm_white" (``level`` percent), "scene" (a
    SceneLibrary look by "category/name" key in ``scene``; ``level``
    scales its intensity - the minimal pause engine of 2026-07-17
    renders blackout / warm_white / scene), "hold_last" (freeze the
    previous song's last look) and "ambient_loop" (screensaver rig
    behaviour) stay data-only until the full v1.8 engine. ``until``
    decides how the pause ends: "trigger" (next song's start trigger)
    or "duration" (``duration_s`` seconds, then follow on).
    """
    mode: str = "hold_last"   # "blackout" | "warm_white" | "scene" | "hold_last" | "ambient_loop"
    level: int = 20           # percent, used by warm_white and scene
    until: str = "trigger"    # "trigger" | "duration"
    duration_s: float = 0.0   # used when until == "duration"
    scene: str = ""           # "category/name" key, used by mode "scene"

    def to_dict(self) -> Dict:
        return {
            "mode": self.mode,
            "level": self.level,
            "until": self.until,
            "duration_s": self.duration_s,
            # Only when set - files from before the scene mode stay
            # byte-identical.
            **({"scene": self.scene} if self.scene else {}),
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'PauseLook':
        return cls(
            mode=data.get("mode", "hold_last"),
            level=data.get("level", 20),
            until=data.get("until", "trigger"),
            duration_s=data.get("duration_s", 0.0),
            scene=data.get("scene", ""),
        )


@dataclass
class SetlistEntry:
    """One slot of the setlist: a song (by name key into
    Configuration.songs), its start trigger, and the pause look that
    plays after it ends."""
    song: str
    trigger: SongTrigger = field(default_factory=SongTrigger)
    pause_after: PauseLook = field(default_factory=PauseLook)

    def to_dict(self) -> Dict:
        return {
            "song": self.song,
            "trigger": self.trigger.to_dict(),
            "pause_after": self.pause_after.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'SetlistEntry':
        return cls(
            song=data.get("song", ""),
            trigger=SongTrigger.from_dict(data.get("trigger") or {}),
            pause_after=PauseLook.from_dict(data.get("pause_after") or {}),
        )


@dataclass
class Setlist:
    """The whole evening: an ordered list of songs with triggers and
    pause looks, plus the sync source the triggers listen to.

    One setlist per config file for now (the design shows one per show
    file)."""
    name: str = ""
    entries: List[SetlistEntry] = field(default_factory=list)
    sync_mode: str = "manual"   # "midi" | "mtc" | "smpte" | "manual"
    sync_device: str = ""       # MIDI/LTC input device hint

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "entries": [e.to_dict() for e in self.entries],
            "sync_mode": self.sync_mode,
            "sync_device": self.sync_device,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'Setlist':
        return cls(
            name=data.get("name", ""),
            entries=[SetlistEntry.from_dict(e) for e in data.get("entries", []) or []],
            sync_mode=data.get("sync_mode", "manual"),
            sync_device=data.get("sync_device", ""),
        )

    @classmethod
    def from_song_names(cls, names) -> 'Setlist':
        """Synthesize a setlist for configs that predate setlists: the
        given songs in sorted-name order, manual triggers, hold-last
        pause looks that wait for the next trigger."""
        return cls(entries=[
            SetlistEntry(
                song=name,
                trigger=SongTrigger(mode="manual"),
                pause_after=PauseLook(mode="hold_last", until="trigger"),
            )
            for name in sorted(names)
        ])


@dataclass
class MidiInputDevice:
    """A MIDI input device configured for triggering shows."""
    name: str              # Profile name (e.g. "Akai APC Mini mk2")
    uid: str               # Device UID for QLC+ (e.g. "APC mini mk2")
    profile: str           # Profile reference for QLC+ (same as name)
    universe_id: int       # QLC+ universe ID (0-based) this device is assigned to
    line: int = 1          # MIDI line number


#: Pages of the pads of a MIDI board on the MIDI tab.
MIDI_PAGES = 3


@dataclass
class SavedLook:
    """A text or picture of the project's pool (``Configuration.look_pool``,
    by name), for the Live tab, the MIDI boards and the timeline. The fields
    are those of ``ColourBlock``; the colours come from where it is used."""
    look: str = ""
    effect_speed: str = "1"
    look_text: str = ""
    look_picture: str = ""
    look_fit: bool = False
    look_drift: bool = False


@dataclass
class MidiBoardMap:
    """What the controls of one MIDI board do on the Live tab: function
    ids (gui/midi/functions.py) by control id (utils/midi/boards.py)."""
    pages: List[Dict[str, str]] = field(
        default_factory=lambda: [{} for _ in range(MIDI_PAGES)])  # pads
    shared: Dict[str, str] = field(default_factory=dict)  # everything else
    #: Controls of a board without a drawing, as far as they were used.
    learned: List[str] = field(default_factory=list)

    def __post_init__(self):
        self.pages = [dict(page or {}) for page in self.pages or ()]
        self.pages += [{} for _ in range(MIDI_PAGES - len(self.pages))]
        self.shared = dict(self.shared or {})
        self.learned = list(self.learned or ())

    def retarget(self, old: str, new: str) -> None:
        """A mark or group has a new name: the function id follows."""
        for table in (*self.pages, self.shared):
            for control, function in table.items():
                if function == old:
                    table[control] = new


@dataclass
class PauseShowConfig:
    """Settings for the auto-generated PAUSE show."""
    enabled: bool = False
    color: str = "#0000FF"
    trigger_device: str = ""
    trigger_channel: int = -1


@dataclass
class Universe:
    id: int
    name: str
    output: Dict[str, any]

    def __post_init__(self):
        if self.name is None:
            self.name = f"Universe {self.id}"



def _process_umask() -> int:
    # os.umask can only be read by setting it; done once at import (on
    # the main thread) because the autosave worker also saves configs.
    current = os.umask(0)
    os.umask(current)
    return current


_UMASK = _process_umask()


def _atomic_write_yaml(filename: str, data) -> None:
    atomic_write(filename, lambda f: yaml.dump(
        data, f, Dumper=_YAML_DUMPER, default_flow_style=False))


def atomic_write(filename: str, write, encoding: Optional[str] = None,
                 binary: bool = False) -> None:
    """``write(file)`` into ``filename`` atomically: temp file in the same
    directory, fsync, then os.replace. A crash or exception mid-dump
    leaves the previous file untouched (a plain open('w') truncates
    it first). Symlinks are followed so the link survives; an existing
    file keeps its permission bits, a new one gets the umask default
    (mkstemp would otherwise leave it private)."""
    target = os.path.realpath(filename)
    directory = os.path.dirname(target)
    # The rename would happily replace a read-only file (only the
    # directory's permissions matter); refuse like open('w') did.
    if os.path.exists(target) and not os.access(target, os.W_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES),
                              filename)
    fd, tmp = tempfile.mkstemp(
        prefix='.' + os.path.basename(target) + '.', suffix='.tmp',
        dir=directory)
    try:
        with os.fdopen(fd, 'wb' if binary else 'w', encoding=encoding) as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())
        try:
            mode = stat.S_IMODE(os.stat(target).st_mode)
        except FileNotFoundError:
            mode = 0o666 & ~_UMASK
        os.chmod(tmp, mode)
        _replace_with_retry(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace_with_retry(src: str, dst: str) -> None:
    # Windows refuses the rename while another process (indexer, virus
    # scanner, a sync client) briefly holds the target open; retry a
    # few times before giving up.
    attempts = 5 if sys.platform == 'win32' else 1
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.1)


def _from_known_keys(cls, data: dict, label: str, unknown: Dict[str, set]):
    """``cls(**data)`` minus the keys ``cls`` does not accept.

    A file written by a newer build can carry fields this one does not
    know; they are dropped (collected into ``unknown[label]`` for one
    warning per kind) instead of crashing the whole load with a
    TypeError. InitVars such as Fixture's legacy ``group`` count as
    known: they are constructor parameters."""
    accepted = inspect.signature(cls).parameters
    extra = [key for key in data if key not in accepted]
    if extra:
        unknown.setdefault(label, set()).update(extra)
        data = {key: value for key, value in data.items()
                if key in accepted}
    return cls(**data)


class PlotTitle(NamedTuple):
    """What the user writes about a project for the venue, printed on the
    plot (gui/plot_title.py). A value: a change makes a new one, so undo and
    the output thread never see half of it. Nothing is filled in by itself,
    and nothing here goes into another project: imports, merges and morphing
    take songs and lamps, never this."""
    show: str = ""
    venue: str = ""
    name: str = ""
    contact: str = ""       # phone or mail
    version: str = ""
    notes: str = ""         # may have several lines

    def filled(self) -> Dict[str, str]:
        """The fields that say something."""
        return {field: text for field, text in self._asdict().items()
                if text.strip()}


@dataclass
class Configuration:
    fixtures: List[Fixture] = field(default_factory=list)
    groups: Dict[str, FixtureGroup] = field(default_factory=dict)
    songs: Dict[str, Song] = field(default_factory=dict)
    setlist: Setlist = field(default_factory=Setlist)
    universes: Dict[int, Universe] = field(default_factory=dict)
    spots: Dict[str, Spot] = field(default_factory=dict)
    workspace_path: Optional[str] = None
    shows_directory: Optional[str] = None  # Directory where show CSV files and audio are stored
    midi_input_devices: List[MidiInputDevice] = field(default_factory=list)
    # {device key (utils/midi/runtime.py): its assignments}. A board that
    # is not in here has the default layout.
    midi_boards: Dict[str, MidiBoardMap] = field(default_factory=dict)
    look_pool: Dict[str, SavedLook] = field(default_factory=dict)
    pause_show: PauseShowConfig = field(default_factory=PauseShowConfig)
    stage_width: float = 10.0  # Stage width in meters
    stage_height: float = 6.0  # Stage depth in meters (called height for compatibility)
    grid_size: float = 0.5  # Grid spacing in meters
    stage_layers: List[StageLayer] = field(default_factory=list)
    stage_elements: List[StageElement] = field(default_factory=list)
    # Universes deleted in the Setup tab with fixtures still patched to
    # them; read them through dark_universes().
    removed_universes: List[int] = field(default_factory=list)
    plot_title: PlotTitle = PlotTitle()

    def remove_universe(self, universe_id: int) -> None:
        """Delete a universe. Fixtures patched to it keep their address
        and have no output until Add Universe brings it back."""
        self.universes.pop(universe_id, None)
        if any(f.universe == universe_id for f in self.fixtures):
            self.removed_universes = sorted(
                {*self.removed_universes, universe_id})

    def dark_universes(self) -> set:
        """The deleted universes that fixtures are still patched to. An
        id without fixtures is forgotten: the next one patched there
        makes a new universe, as everywhere."""
        return {f.universe for f in self.fixtures
                if f.universe in self.removed_universes
                and f.universe not in self.universes}

    def _all_light_blocks(self):
        for song in self.songs.values():
            for lane in (song.timeline_data.lanes if song.timeline_data
                         else []):
                yield from lane.light_blocks

    def blocks_aiming_at_spot(self, name: str) -> int:
        """How many movement blocks of all songs target the mark."""
        return sum(1 for light_block in self._all_light_blocks()
                   for block in light_block.movement_blocks
                   if block.target_spot_name == name)

    def rename_spot(self, old_name: str, new_name: str) -> None:
        """Rename a mark (it keeps its place in the list) and every
        movement that aims at it."""
        # Playback reads both on its own thread: no frame in between.
        with TIMELINE_EDIT_LOCK:
            self.spots[old_name].name = new_name
            self.spots = {(new_name if key == old_name else key): spot
                          for key, spot in self.spots.items()}
            retarget_spot(self._all_light_blocks(), old_name, new_name)
        for board in self.midi_boards.values():
            board.retarget(f"position:mark:{old_name}",
                           f"position:mark:{new_name}")
        for song in self.songs.values():
            for effect in song.effects:     # legacy, converted on demand
                if effect.spot == old_name:
                    effect.spot = new_name

    def get_stage_layer(self, name: str) -> Optional[StageLayer]:
        return next((l for l in self.stage_layers if l.name == name), None)

    def layers_by_height(self) -> List[StageLayer]:
        """The stage layers as every list, menu and plot shows them: the
        lowest first, equal heights in the order they were made. The order
        in the project stays as it is."""
        return sorted(self.stage_layers, key=lambda layer: layer.z_height)

    def is_fixture_visible(self, fixture: Fixture) -> bool:
        """False only when the fixture sits on a hidden stage layer.

        Fixtures without a layer, or referencing a layer that no longer
        exists, are always visible.
        """
        if not fixture.layer:
            return True
        layer = self.get_stage_layer(fixture.layer)
        return layer.visible if layer is not None else True

    @classmethod
    def from_workspace(cls, workspace_path: str) -> 'Configuration':
        """Create Configuration from QLC+ workspace file"""
        fixture_definitions = cls._scan_fixture_definitions()
        fixtures_data = cls._parse_workspace(workspace_path, fixture_definitions)

        config = cls(fixtures=[], groups={}, workspace_path=workspace_path)

        for fixture_data in fixtures_data:
            # Get fixture definition for type info
            fixture_def = fixture_definitions.get(
                (fixture_data['Manufacturer'], fixture_data['Model']))

            # Create FixtureMode objects from the available modes
            modes = []
            if fixture_data['AvailableModes']:
                for mode in fixture_data['AvailableModes']:
                    modes.append(FixtureMode(
                        name=mode['name'],
                        channels=mode['channels']
                    ))

            fixture = Fixture(
                universe=fixture_data['Universe'],
                address=fixture_data['Address'],
                manufacturer=fixture_data['Manufacturer'],
                model=fixture_data['Model'],
                name=fixture_data['Name'],
                group=fixture_data['Group'],
                current_mode=fixture_data['CurrentMode'],
                available_modes=modes,
                type=fixture_def['type'] if fixture_def else "PAR",  # Default to PAR if no definition found
                x=fixture_data.get('X', 0.0),
                y=fixture_data.get('Y', 0.0),
                z=fixture_data.get('Z', 0.0),
                # Orientation defaults (from workspace, these are set to defaults)
                mounting="hanging",
                yaw=0.0,
                pitch=0.0,
                roll=0.0,
                orientation_uses_group_default=True,
                z_uses_group_default=True
            )
            config.fixtures.append(fixture)

            for group_name in fixture.groups:
                if group_name not in config.groups:
                    config.groups[group_name] = FixtureGroup(group_name, [])
                config.groups[group_name].fixtures.append(fixture)

        for group in config.groups.values():
            group.apply_fixture_order()

        return config

    def audio_bundle_dir(self, create: bool = False) -> Optional[str]:
        """Resolve the directory audio files live in for this config.

        Resolution order:
        1. ``<dir of self._loaded_from>/audiofiles/`` - the new v1.0 layout
           where audio bundles next to the config.
        2. ``<self.shows_directory>/audiofiles/`` - the legacy layout from
           when ``shows_directory`` was authoritative; kept as a fallback
           so existing configs keep finding their audio files.

        Returns ``None`` when neither path is resolvable (a config that
        has never been saved AND has no shows_directory hint).

        With ``create=True``, ensures the directory exists (for the
        primary path only). Used when copying a freshly loaded audio file
        into the bundle.
        """
        loaded_from = getattr(self, '_loaded_from', None)
        if loaded_from:
            primary = os.path.join(os.path.dirname(loaded_from), 'audiofiles')
            if create:
                os.makedirs(primary, exist_ok=True)
                return primary
            if os.path.exists(primary):
                return primary
        if self.shows_directory:
            legacy = os.path.join(self.shows_directory, 'audiofiles')
            if os.path.exists(legacy):
                return legacy
        if loaded_from and create:
            # Caller explicitly asked us to create; return the primary
            # path even though we already returned it above (defensive).
            return os.path.join(os.path.dirname(loaded_from), 'audiofiles')
        return None

    def save(self, filename: str):
        """Save the project to its YAML file and make that file the
        project's location."""
        self.write_copy(filename)

        # Track save location so audio_bundle_dir resolves correctly after
        # Save As (file moved relative to where audio was last written).
        self._loaded_from = os.path.abspath(filename)

    def write_copy(self, filename: str):
        """Write the bytes ``save`` would write, without moving the
        project there: backups and content hashes go to files that are
        not the project, and must not redirect its audio bundle."""
        from config.migrations import (CURRENT_SCHEMA_VERSION,
                                       SCHEMA_VERSION_KEY)
        data = {
            # Load runs config/migrations.py steps from this stamp up.
            SCHEMA_VERSION_KEY: CURRENT_SCHEMA_VERSION,
            # `groups` is the only membership key written; the legacy
            # `group` key is load-only since multi-group stage 5.
            'fixtures': [_saved_fixture(f) for f in self.fixtures],
            'groups': {
                name: {
                    'name': group.name,
                    'color': group.color,
                    'default_mounting': group.default_mounting,
                    'default_yaw': group.default_yaw,
                    'default_pitch': group.default_pitch,
                    'default_roll': group.default_roll,
                    'default_z_height': group.default_z_height,
                    'lighting_role': group.lighting_role,
                    'export_intensity': group.export_intensity,
                    # Canonical topology (v1.5): the order every indexed
                    # target and chase consumes, pinned by name.
                    'fixture_order': [f.name for f in group.fixtures],
                    'order_mode': group.order_mode,
                    # Only when set: other files stay as they were.
                    **({'matrix': group.matrix.to_dict()}
                       if group.matrix is not None else {}),
                    'fixtures': [_saved_fixture(f) for f in group.fixtures]
                }
                for name, group in self.groups.items()
            },
            'universes': {
                str(universe.id): {
                    'name': universe.name,
                    'output': universe.output
                }
                for universe in self.universes.values()
            },
            'songs': {
                song.name: song.to_dict()
                for song in self.songs.values()
            },
            'setlist': self.setlist.to_dict() if self.setlist else Setlist().to_dict(),
            'midi_input_devices': [asdict(d) for d in self.midi_input_devices] if self.midi_input_devices else None,
            'pause_show': asdict(self.pause_show) if self.pause_show and self.pause_show.enabled else None,
            'spots': {
                name: asdict(spot)
                for name, spot in self.spots.items()
            },
            'workspace_path': self.workspace_path,
            'shows_directory': self.shows_directory,
            # Stage geometry — historically lost on round-trip because
            # save() didn't emit and load() didn't read these. The
            # Stage tab's stage-size spinboxes effectively reset on
            # every config load. Persist them now.
            'stage_width': self.stage_width,
            'stage_height': self.stage_height,
            'grid_size': self.grid_size,
            'stage_layers': [asdict(layer) for layer in self.stage_layers],
            'stage_elements': [asdict(e) for e in self.stage_elements],
        }
        if self.midi_boards:
            data['midi_boards'] = {
                key: asdict(board) for key, board in self.midi_boards.items()}
        if self.look_pool:
            data['look_pool'] = {
                name: asdict(saved) for name, saved in self.look_pool.items()}
        dark = self.dark_universes()
        if dark:
            data['removed_universes'] = sorted(dark)
        # Only when something is in it: other files stay as they were.
        if self.plot_title.filled():
            data['plot_title'] = self.plot_title.filled()

        from config.compact_serializer import compact_serialize
        data = compact_serialize(data)

        _atomic_write_yaml(filename, data)

    @classmethod
    def load(cls, filename: str) -> 'Configuration':
        """Load configuration from YAML file"""
        with open(filename, 'r') as f:
            data = yaml.load(f, Loader=_YAML_SAFE_LOADER)

        # Raw-dict schema migrations (config/migrations.py): runs every
        # step from the file's `schema_version` (missing = 0) up to the
        # current one, on the compact dict, before expansion. Legacy
        # `shows:` -> `songs`, fixture `group:` -> `groups` and the
        # deprecated fixture `direction` / `rotation` drop live there.
        from config.migrations import migrate
        from utils import user_warnings
        _version, migration_warnings = migrate(data)
        for warning in migration_warnings:
            user_warnings.warn(warning, category="config-load")

        from config.compact_serializer import expand_compact
        data = expand_compact(data)

        # Keys a newer build wrote that this one does not know, per
        # kind; dropped on construction, reported once below.
        unknown_keys: Dict[str, set] = {}

        # Convert dictionary back to Configuration object
        fixtures = []
        for f_data in data.get('fixtures', []):
            if 'available_modes' in f_data:
                modes = []
                for mode_data in f_data['available_modes']:
                    mode = FixtureMode(
                        name=mode_data['name'],
                        channels=mode_data['channels']
                    )
                    modes.append(mode)
                f_data['available_modes'] = modes

            fixtures.append(
                _from_known_keys(Fixture, f_data, 'Fixtures', unknown_keys))

        # Reconcile stored mode names against the resolved definitions.
        # A GDTF definition can shadow a same-identity .qxf and carry
        # differently-named modes; without this, such fixtures fall back
        # to empty channel maps (docs/gdtf-coverage-note.md item 4).
        from utils.fixture_io import reconcile_fixture_modes
        for warning in reconcile_fixture_modes(fixtures):
            user_warnings.warn(warning, category="config-load")

        # Not a schema step (config/migrations.py): this also repairs
        # hand-edited or imported angles, so it runs on every load.
        # Bring stored orientations onto the canonical mounting table
        # (utils/orientation.py). Configs written before 2026-07-12 saved
        # `mounting: hanging` next to yaw/pitch/roll = 0, and every
        # consumer used the zeros and ignored the mounting - so a hanging
        # rig aimed as if it were wall-mounted. Custom orientations are
        # left untouched; the rewrite is idempotent.
        from utils.orientation import migrate_orientation_angles
        for fixture in fixtures:
            fixture.yaw, fixture.pitch, fixture.roll = \
                migrate_orientation_angles(fixture.mounting, fixture.yaw,
                                           fixture.pitch, fixture.roll)

        # Handle groups with colors and orientation defaults
        # Groups reference the same fixture objects as the top-level fixtures list
        groups = {}
        for name, group_data in data.get('groups', {}).items():
            # Find fixtures that belong to this group from the top-level
            # fixtures. Membership is the full `groups` list, so a fixture
            # appears in every group it lists.
            group_fixtures = [f for f in fixtures if name in f.groups]

            group_mounting = group_data.get('default_mounting', 'hanging')
            group_yaw, group_pitch, group_roll = migrate_orientation_angles(
                group_mounting,
                group_data.get('default_yaw', 0.0),
                group_data.get('default_pitch', 0.0),
                group_data.get('default_roll', 0.0),
            )
            groups[name] = FixtureGroup(
                name=name,
                fixtures=group_fixtures,
                color=group_data.get('color', '#808080'),
                # Orientation defaults (canonical angles - migrated above)
                default_mounting=group_mounting,
                default_yaw=group_yaw,
                default_pitch=group_pitch,
                default_roll=group_roll,
                default_z_height=group_data.get('default_z_height', 3.0),
                lighting_role=group_data.get('lighting_role', ''),
                export_intensity=group_data.get('export_intensity', 255),
                # Deterministic topology: a stored order re-applies; a
                # config from before the field snapshots its derived
                # order (identical to today's behavior, now pinned).
                fixture_order=group_data.get('fixture_order', []),
                order_mode=group_data.get('order_mode', 'manual'),
                matrix=MatrixGrid.from_dict(group_data.get('matrix')),
            )
            groups[name].apply_fixture_order()

        # Handle songs (legacy `shows:` was migrated to `songs` by the
        # schema step above)
        songs = {}
        if 'songs' in data:
            for song_name, song_data in data['songs'].items():
                songs[song_name] = Song.from_dict(song_name, song_data)

        # v1.7 (docs/timeline-ramps-plan.md D5): same-sublane overlaps
        # without a crossfade flag follow the "latest start wins while
        # active" rule. List them once per song so they can be found
        # and converted; a file without overlaps reports nothing.
        from utils.timeline_sampling import legacy_overlap_count
        for song_name, song in songs.items():
            overlaps = legacy_overlap_count(song)
            if overlaps:
                user_warnings.warn(
                    f"Song '{song_name}': {overlaps} overlapping "
                    f"block(s) in one sublane without a crossfade "
                    f"(the later block wins while it plays)",
                    category="config-load")

        # Not a schema step either: a tempo of 0 (edited by hand, written
        # by a script) would stop every calculation of the song.
        from utils.project_check import check_project, repair_tempo
        for song in songs.values():
            for warning in repair_tempo(song):
                user_warnings.warn(warning, category="config-load")

        # Handle setlist. Configs that predate setlists (legacy `shows:`
        # files) get one synthesized from the sorted song names: manual
        # triggers, hold-last pause looks until the next trigger.
        setlist_data = data.get('setlist')
        if setlist_data:
            setlist = Setlist.from_dict(setlist_data)
        else:
            setlist = Setlist.from_song_names(songs.keys())

        # Handle universes
        universes = {}
        if 'universes' in data:
            for universe_id_str, universe_data in data['universes'].items():
                universe_id = int(universe_id_str)
                universes[universe_id] = Universe(
                    id=universe_id,
                    output=universe_data.get('output', {
                        'plugin': 'E1.31',
                        'line': '0',
                        'parameters': {
                            'ip': f'192.168.1.{universe_id}',
                            'port': '6454',
                            'subnet': '0',
                            'universe': str(universe_id)
                        }
                    }),
                    name=universe_data.get('name', f"Universe {universe_id}")
                )

        # Handle spots
        spots = {}
        if 'spots' in data:
            for spot_name, spot_data in data['spots'].items():
                spots[spot_name] = _from_known_keys(
                    Spot, spot_data, 'Marks', unknown_keys)

        # Handle MIDI input devices
        midi_input_devices = []
        if 'midi_input_devices' in data and data['midi_input_devices']:
            for dev_data in data['midi_input_devices']:
                midi_input_devices.append(_from_known_keys(
                    MidiInputDevice, dev_data, 'MIDI input devices',
                    unknown_keys))

        # Handle pause show config
        pause_show_data = data.get('pause_show')
        pause_show = _from_known_keys(
            PauseShowConfig, pause_show_data, 'Pause show', unknown_keys) \
            if pause_show_data else PauseShowConfig()

        config = cls(
            fixtures=fixtures,
            groups=groups,
            universes=universes,
            songs=songs,
            setlist=setlist,
            spots=spots,
            midi_input_devices=midi_input_devices,
            midi_boards={
                key: _from_known_keys(MidiBoardMap, board_data or {},
                                      'MIDI boards', unknown_keys)
                for key, board_data in (data.get('midi_boards')
                                        or {}).items()},
            look_pool={
                str(name): _from_known_keys(SavedLook, saved or {},
                                            'Texts and pictures', unknown_keys)
                for name, saved in (data.get('look_pool') or {}).items()},
            pause_show=pause_show,
            workspace_path=data.get('workspace_path'),
            shows_directory=data.get('shows_directory'),
            # Stage geometry; fall back to dataclass defaults when the
            # YAML predates the field (older saved configs).
            stage_width=data.get('stage_width', 10.0),
            stage_height=data.get('stage_height', 6.0),
            grid_size=data.get('grid_size', 0.5),
            stage_layers=[
                _from_known_keys(StageLayer, layer_data, 'Stage layers',
                                 unknown_keys)
                for layer_data in data.get('stage_layers', [])
            ],
            stage_elements=[
                _from_known_keys(StageElement, element_data,
                                 'Stage elements', unknown_keys)
                for element_data in data.get('stage_elements', [])
            ],
            removed_universes=[
                int(u) for u in data.get('removed_universes') or []],
            # Written by hand, a version may be a number.
            plot_title=_from_known_keys(PlotTitle, {
                key: "" if text is None else str(text)
                for key, text in (data.get('plot_title') or {}).items()},
                'Title block', unknown_keys),
        )

        from utils.stage_element_catalog import repair_towers
        repair_towers(config)

        # Transient attribute (not persisted): the path the config was loaded
        # from. Used by audio-bundle-dir resolution so audio files referenced
        # by filename land under <config_dir>/audiofiles/ regardless of where
        # the user copied the config from.
        config._loaded_from = os.path.abspath(filename)

        for label, keys in unknown_keys.items():
            user_warnings.warn(
                f"{label}: ignored keys this version does not know "
                f"(file written by a newer build?): "
                f"{', '.join(sorted(keys))}",
                category="config-load")

        # Heal a shows_directory that travelled from another machine:
        # the field stores an ABSOLUTE path verbatim, so a hand-copied
        # project carries the other PC's user directory (the Stellwerk
        # kit's C:/Users/<other user>/... walked makedirs into a
        # PermissionError, 2026-07-17). When the stored directory does
        # not exist HERE, the config's own directory is the only
        # sensible anchor; an existing directory is kept - legacy
        # layouts point it elsewhere on purpose.
        if config.shows_directory \
                and not os.path.isdir(config.shows_directory):
            config.shows_directory = os.path.dirname(config._loaded_from)

        # What the file says but the app cannot do (unknown effects,
        # missing marks, values off the scale). Reports only, and a fault
        # it trips over must not keep the project from opening.
        try:
            for warning in check_project(config):
                user_warnings.warn(warning, category="config-load")
        except Exception:
            logger.exception("The check of the project failed")

        return config

    @staticmethod
    def _scan_fixture_definitions():
        """Scan QLC+ fixture definitions (full-library sweep for .qxw import)."""
        from utils.fixture_library import iter_definitions

        fixture_definitions = {}
        for defn in iter_definitions():
            fixture_definitions[(defn.manufacturer, defn.model)] = {
                'path': defn.path,
                'modes': [
                    {
                        'name': mode.name,
                        'channels': len(mode.channels),
                        'type': defn.legacy_type,  # Same type for all modes
                    }
                    for mode in defn.modes
                ],
                'type': defn.legacy_type,
            }
        return fixture_definitions

    @staticmethod
    def _parse_workspace(workspace_path: str, fixture_definitions: dict) -> List[Dict]:
        """
        Parse QLC+ workspace file and extract fixture data

        Args:
            workspace_path: Path to QLC+ workspace file
            fixture_definitions: Dictionary of fixture definitions

        Returns:
            List of fixture data dictionaries
        """
        try:
            tree = ET.parse(workspace_path)
            root = tree.getroot()
            ns = {'qlc': 'http://www.qlcplus.org/Workspace'}

            # Extract fixtures with their groups
            fixtures_data = []
            existing_groups = set()

            # First pass - collect all groups
            for group in root.findall(".//qlc:Engine/qlc:ChannelsGroup", ns):
                existing_groups.add(group.get('Name'))

            # Second pass - process fixtures
            for fixture in root.findall(".//qlc:Engine/qlc:Fixture", ns):
                fixture_id = fixture.find("qlc:ID", ns).text
                manufacturer = fixture.find("qlc:Manufacturer", ns).text
                model = fixture.find("qlc:Model", ns).text
                current_mode = fixture.find("qlc:Mode", ns).text

                # Get channel count from workspace (this is the actual count for the current mode)
                channels_elem = fixture.find("qlc:Channels", ns)
                workspace_channels = int(channels_elem.text) if channels_elem is not None else 6

                # Find group for this fixture
                group_name = ""
                for group in root.findall(".//qlc:Engine/qlc:ChannelsGroup", ns):
                    channel_pairs = group.text.split(',')
                    fixture_ids = set(channel_pairs[::2])  # Take every other item (fixture IDs)

                    if fixture_id in fixture_ids:
                        group_name = group.get('Name')
                        break

                # Get fixture definition if available
                fixture_def = fixture_definitions.get((manufacturer, model))

                # Use fixture definition modes if available, otherwise create from workspace data
                if fixture_def and fixture_def['modes']:
                    available_modes = fixture_def['modes']
                else:
                    # Fallback: create a single mode from workspace data
                    available_modes = [{
                        'name': current_mode,
                        'channels': workspace_channels,
                        'type': 'PAR'  # Default type
                    }]

                fixtures_data.append({
                    'Universe': int(fixture.find("qlc:Universe", ns).text) + 1,
                    'Address': int(fixture.find("qlc:Address", ns).text) + 1,
                    'Manufacturer': manufacturer,
                    'Model': model,
                    'Name': fixture.find("qlc:Name", ns).text,
                    'Group': group_name,
                    'CurrentMode': current_mode,
                    'AvailableModes': available_modes,
                    'WorkspaceChannels': workspace_channels  # Store for validation
                })

            return fixtures_data

        except ET.ParseError as e:
            raise ValueError(f"Invalid workspace file format: {e}")
        except Exception as e:
            raise RuntimeError(f"Error parsing workspace file: {e}")

    def node_for_new_universe(self, universe_id) -> str:
        """The ArtNet address of the universe before this one ("" when no
        universe has one): most likely the next output of the same node.
        Broadcast only where there is no node at all."""
        nodes = {}
        for uid, universe in self.universes.items():
            output = universe.output or {}
            ip = ((output.get('parameters') or {}).get('ip') or '').strip()
            if output.get('plugin') == 'ArtNet' and ip:
                nodes[uid] = ip
        nodes = {uid: ip for uid, ip in nodes.items()
                 if ip != '255.255.255.255'} or nodes
        before = [uid for uid in nodes if uid < universe_id]
        return nodes[max(before) if before else min(nodes)] if nodes else ''

    def ensure_universes_for_fixtures(self):
        """
        Ensure universes exist for all fixtures.

        Creates universes automatically based on fixture assignments,
        never one that was deleted with fixtures on it (dark_universes).
        They go to the ArtNet node of the project. Without one the address
        stays empty, and the app broadcasts them.

        Returns:
            bool: True if any universes were created, False if all already existed
        """
        self.removed_universes = sorted(self.dark_universes())
        if not self.fixtures:
            # No fixtures, nothing to do
            return False

        # Collect all unique universe IDs from fixtures
        universe_ids_needed = set()
        for fixture in self.fixtures:
            universe_ids_needed.add(fixture.universe)

        # Find missing universes
        existing_ids = set(self.universes.keys())
        missing_ids = universe_ids_needed - existing_ids \
            - set(self.removed_universes)

        if not missing_ids:
            # All needed universes already exist
            return False

        # Create universes for each missing ID
        for universe_id in sorted(missing_ids):
            self.universes[universe_id] = Universe(
                id=universe_id,
                name=f"Universe {universe_id}",
                output={
                    'plugin': 'ArtNet',
                    'line': '0',
                    'parameters': {
                        'ip': self.node_for_new_universe(universe_id),
                        'port': '6454',
                        'subnet': '0',
                        'universe': str(max(0, universe_id - 1))  # 0-based
                    }
                }
            )

        logger.info(f"Auto-created {len(missing_ids)} universe(s) for visualizer: {sorted(missing_ids)}")

        return True
