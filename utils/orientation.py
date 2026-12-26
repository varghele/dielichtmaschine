# utils/orientation.py
# Orientation utilities for fixture rotation matrices and pan/tilt calculations

import math
from functools import lru_cache

import numpy as np
from typing import Tuple


# ---------------------------------------------------------------------------
# Mounting presets (restored 2026-07-13 to the pre-rebrand convention)
#
# ABSOLUTE fixture orientations, as (yaw, pitch, roll) in degrees. The
# stored yaw/pitch/roll on a Fixture / FixtureGroup ARE these angles -
# nothing adds a hidden base rotation on top; `mounting` is the label of
# the preset those angles came from.
#
# These are BODY-ORIENTATION angles: they say how the chassis SITS
# (which way is up, which face is against the wall), not where the beam
# points at pan/tilt-home. A moving head's actual aim comes from the
# pan/tilt solve (calculate_pan_tilt), which the visualizer reproduces
# with the same matrix - so the closed loop lands the beam on target for
# ANY body orientation. The rotation convention every consumer uses:
#   R = Ry(yaw) @ Rx(pitch) @ Rz(roll), applied to the chassis, in the
#   scene frame stage (x, y, z_height) -> scene (x, z_height, y).
# Stage frame: +X stage right, +Y upstage (the AUDIENCE is -Y), +Z up.
#
# HISTORY - do not "re-fix" this by beam-direction reasoning again.
# On 2026-07-12 (commit c5c72c1) this table was replaced with a set
# derived by asking "where must the pan/tilt-HOME beam point" (hanging ->
# straight down, etc.). That was the wrong lens: hanging is a body flip,
# not a home-beam direction, and the change broke every mover rig that
# had been correct before the rebrand (verified against real fixtures by
# the user, 2026-07-13). The pre-rebrand values below are the ones that
# actually behave like the real world; hanging is a +90 pitch that flips
# the chassis to hang from the truss.
#
# Configs written by the 2026-07-12 version (or with all-zero angles) are
# corrected on config load - see migrate_orientation_angles.
# ---------------------------------------------------------------------------
MOUNTING_PRESET_ANGLES = {
    'hanging':    (0.0, 90.0, 0.0),    # chassis flipped, hung from truss
    'standing':   (0.0, -90.0, 0.0),   # chassis upright on the deck
    # ALL FOUR wall presets carried their opposite's yaw in the
    # pre-rebrand table (user-verified against the visualizer,
    # back/front 2026-07-13, left/right same day): yaw -90 faces stage
    # LEFT, so it is the right-wall mount; yaw 0 faces UPSTAGE, the
    # front-wall mount. Swapped here; migration corrects configs saved
    # with the old pairs.
    'wall_left':  (90.0, 0.0, 0.0),    # stage-left wall, facing stage right
    'wall_right': (-90.0, 0.0, 0.0),   # stage-right wall, facing stage left
    'wall_back':  (180.0, 0.0, 0.0),   # back wall, facing the audience
    'wall_front': (0.0, 0.0, 0.0),     # downstage, facing upstage
}

DEFAULT_MOUNTING = 'hanging'

# The wrong 2026-07-12 "beam-direction" table (commit c5c72c1), kept ONLY
# so config load can recognise angles that version wrote and correct them
# back to the table above. Never use these to orient anything.
_BEAM_MATH_ANGLES = {
    'hanging':    (0.0, 0.0, -90.0),
    'standing':   (0.0, 0.0, 90.0),
    'wall_left':  (0.0, 0.0, 0.0),
    'wall_right': (180.0, 0.0, 0.0),
    'wall_back':  (90.0, 0.0, 0.0),
    'wall_front': (-90.0, 0.0, 0.0),
}

# Values the pre-rebrand table (and the 2026-07-13 revert, briefly)
# shipped for mountings whose pair was swapped: each wall carried its
# opposite's yaw. Recognised by migration and corrected to the table
# above. wall_back's old value was all zeros, which the zero rule
# already migrates.
_SWAPPED_WALL_ANGLES = {
    'wall_front': (180.0, 0.0, 0.0),
    'wall_left':  (-90.0, 0.0, 0.0),
    'wall_right': (90.0, 0.0, 0.0),
}


def preset_angles(mounting: str) -> Tuple[float, float, float]:
    """The absolute (yaw, pitch, roll) for a mounting preset."""
    return MOUNTING_PRESET_ANGLES.get(
        mounting, MOUNTING_PRESET_ANGLES[DEFAULT_MOUNTING])


def _same_angles(a, b, tol: float = 0.01) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def preset_of(yaw: float, pitch: float, roll: float,
              tol: float = 0.1) -> str:
    """The mounting preset these angles are, "" for none. The one place
    that recognises a preset: the panel, the dialog, the plan and its
    legend ask here.

    A lamp that hangs or stands does so whichever way it is turned, so its
    yaw does not count. That of a wall mount says which wall it is."""
    for name, (its_yaw, its_pitch, its_roll) in MOUNTING_PRESET_ANGLES.items():
        off = 0.0 if name in ('hanging', 'standing') else \
            (yaw - its_yaw + 180.0) % 360.0 - 180.0
        if all(abs(a) < tol for a in (off, pitch - its_pitch,
                                      roll - its_roll)):
            return name
    return ""


@lru_cache(maxsize=4096)     # the plan asks at every repaint
def mounting_sign(mounting: str, yaw: float, pitch: float,
                  roll: float) -> Tuple[str, bool]:
    """What the plan shows of how a lamp is mounted: "hanging",
    "standing", "wall" or "own", and whether it is tilted out of that.

    The angles count. ``mounting``, the label, says only what a lamp was
    before it was tilted, or that a wall mount turned with its truss is
    still one. All zeros are angles nobody has set yet: they stand for the
    preset of the label, as in the panel and after loading
    (:func:`migrate_orientation_angles`), and not for a wall in front."""
    unset = not (yaw or pitch or roll)
    name = "" if unset else preset_of(yaw, pitch, roll)
    if name in ('hanging', 'standing'):
        return name, False
    if name or mounting.startswith('wall_'):
        return "wall", False
    if mounting in ('hanging', 'standing'):
        return mounting, not unset
    return ("wall", False) if unset else ("own", True)


def migrate_orientation_angles(mounting: str, yaw: float, pitch: float,
                               roll: float) -> Tuple[float, float, float]:
    """Bring one stored orientation up to the canonical table.

    Rewrites the angles to :func:`preset_angles` when they are the ones
    a broken version wrote for this mounting, namely:

    - EXACTLY the wrong 2026-07-12 "beam-direction" preset for this
      mounting (:data:`_BEAM_MATH_ANGLES`) - a config saved by that
      version, so its damage is undone on the next load.
    - EXACTLY the swapped wall value an earlier table shipped for this
      mounting (:data:`_SWAPPED_WALL_ANGLES` - wall_front carried the
      back-wall yaw).
    - ALL ZERO - a fixture placed but never given an explicit
      orientation; take the mounting's preset so a `hanging` fixture
      actually hangs (and an old-table `wall_back`, stored as zeros,
      faces the audience again).

    Anything else is a deliberate custom orientation and is left alone.
    Idempotent: no canonical value is all-zero (except wall_front,
    which maps to itself), a beam-math value, or its own mounting's
    swapped value.
    """
    angles = (yaw, pitch, roll)
    if mounting not in MOUNTING_PRESET_ANGLES:
        return angles
    if _same_angles(angles, (0.0, 0.0, 0.0)) or \
            _same_angles(angles, _BEAM_MATH_ANGLES[mounting]) or \
            (mounting in _SWAPPED_WALL_ANGLES and
             _same_angles(angles, _SWAPPED_WALL_ANGLES[mounting])):
        return preset_angles(mounting)
    return angles


def turn_orientation(mounting: str, yaw: float, pitch: float, roll: float,
                     degrees: float) -> Tuple[str, float, float, float]:
    """The orientation (mounting, yaw, pitch, roll) after turning the
    fixture by ``degrees`` about the vertical, clockwise as seen on the
    stage plan: what a lamp does when its truss is turned.

    Yaw is the outermost rotation, so it takes the whole turn, with the
    same sign: +yaw takes stage +X to -Y, which is clockwise on the plan
    (the audience is at the bottom). The mounting follows when the result
    is a preset (a left wall mount turned by 90 faces the audience):
    otherwise config load would take angles such as all zeros for ones a
    broken version wrote and turn the lamp back."""
    yaw, pitch, roll = migrate_orientation_angles(mounting, yaw, pitch, roll)
    yaw = 180.0 - (180.0 - yaw - degrees) % 360.0       # -180 < yaw <= 180
    for name, angles in MOUNTING_PRESET_ANGLES.items():
        if _same_angles(angles, (yaw, pitch, roll)):
            mounting = name
    return mounting, yaw, pitch, roll


def fixture_rotation_matrix(yaw: float, pitch: float,
                            roll: float) -> np.ndarray:
    """The fixture's absolute orientation as a 3x3 matrix in the scene
    frame: R = Ry(yaw) @ Rx(pitch) @ Rz(roll).

    THE one rotation convention. The visualizer's beam chain
    (visualizer/renderer/composable_fixtures._compute_beam_dir_world)
    and :func:`calculate_pan_tilt` below both build exactly this, so a
    beam aimed by the solver lands where the renderer draws it.
    """
    y, p, r = math.radians(yaw), math.radians(pitch), math.radians(roll)
    Ry = np.array([[math.cos(y), 0, math.sin(y)],
                   [0, 1, 0],
                   [-math.sin(y), 0, math.cos(y)]])
    Rx = np.array([[1, 0, 0],
                   [0, math.cos(p), -math.sin(p)],
                   [0, math.sin(p), math.cos(p)]])
    Rz = np.array([[math.cos(r), -math.sin(r), 0],
                   [math.sin(r), math.cos(r), 0],
                   [0, 0, 1]])
    return Ry @ Rx @ Rz


def plan_axes(yaw: float, pitch: float, roll: float) -> np.ndarray:
    """The axes of the body as the stage plan and the plot show them: one
    row each for local X (the length of a bar), Y and Z (the side the
    light leaves; of a moving head the side away from its base), with the
    columns right on the page, down the page (to the audience) and up,
    towards the reader."""
    scene = fixture_rotation_matrix(yaw, pitch, roll)
    return np.stack([scene[0], -scene[2], scene[1]], axis=1)


#: Below this share of its length an axis counts as vertical (3 degrees).
PLAN_VERTICAL = 0.05


#: Fixture types drawn as a bar, twice as long as the other symbols.
BAR_TYPES = ("BAR", "PIXELBAR", "SUNSTRIP")


@lru_cache(maxsize=4096)     # the plan asks at every repaint
def plan_symbol_angle(yaw: float, pitch: float, roll: float,
                      bar: bool = False) -> float:
    """The angle (degrees, clockwise) a fixture symbol is turned by on the
    stage plan and the plot, from the orientation the 3D view uses.

    The front of a symbol, its tick, is its local +X and shows where the
    light goes. A hanging or standing lamp sends it straight down or up:
    its tick is the side that comes to the front when the lamp is tilted
    up to a wall mount of the same yaw, so it still shows how the lamp is
    turned. A ``bar`` lies along local X and has its front at the top
    (-Y). An upright one has no length on the plan and lies across its
    front."""
    along, _, front = plan_axes(yaw, pitch, roll)
    length = math.degrees(math.atan2(along[1], along[0]))
    if math.hypot(front[0], front[1]) < PLAN_VERTICAL:
        return length if bar else length - 90.0
    facing = math.degrees(math.atan2(front[1], front[0]))
    if not bar:
        return facing
    if math.hypot(along[0], along[1]) < PLAN_VERTICAL:
        return facing + 90.0
    if math.cos(math.radians(length - 90.0 - facing)) < 0:
        length += 180.0     # the light leaves at the other long side
    return length


def calculate_pan_tilt(
    fixture_x: float, fixture_y: float, fixture_z: float,
    target_x: float, target_y: float, target_z: float,
    mounting: str, yaw: float, pitch: float, roll: float,
    pan_range: float = 540.0, tilt_range: float = 270.0
) -> Tuple[float, float]:
    """
    Calculate pan and tilt angles for a fixture to point at a world position.

    Uses the same coordinate system as the visualizer:
    - Stage coordinates: X=right, Y=toward audience, Z=up
    - Visualizer 3D: X=right, Y=up, Z=depth (stage Y -> 3D Z, stage Z -> 3D Y)
    - Fixture local: beam points +X at pan=0, tilt=0
    - Pan rotates around local Z, Tilt rotates around local Y (negative)

    Args:
        fixture_x, fixture_y, fixture_z: Fixture position in stage space (meters)
        target_x, target_y, target_z: Target position in stage space (meters)
        mounting: Mounting preset name (not currently used - orientation is explicit)
        yaw, pitch, roll: Fixture orientation angles (degrees) - already includes mounting
        pan_range: Total pan range in degrees (default 540)
        tilt_range: Total tilt range in degrees (default 270)

    Returns:
        Tuple of (pan_degrees, tilt_degrees) where:
        - pan_degrees: Pan angle in degrees (0 = center/home)
        - tilt_degrees: Tilt angle in degrees (0 = center/home)
    """
    # Calculate direction vector from fixture to target in stage coordinates
    dx_stage = target_x - fixture_x
    dy_stage = target_y - fixture_y
    dz_stage = target_z - fixture_z

    length = math.sqrt(dx_stage*dx_stage + dy_stage*dy_stage + dz_stage*dz_stage)
    if length < 0.001:  # Target is at fixture position
        return 0.0, 0.0

    # Normalize direction
    dx_stage /= length
    dy_stage /= length
    dz_stage /= length

    # Convert to visualizer 3D coordinates (Y-up):
    # Stage X -> 3D X, Stage Y -> 3D Z, Stage Z -> 3D Y
    target_dir_3d = np.array([dx_stage, dz_stage, dy_stage])

    # Fixture orientation, in the ONE convention (same matrix the
    # visualizer's beam chain builds); transpose = world -> local.
    fixture_orientation = fixture_rotation_matrix(yaw, pitch, roll)

    # Transform target direction to fixture-local space
    local_dir = fixture_orientation.T @ target_dir_3d

    # Now we need to find pan and tilt such that:
    # pan_mat @ tilt_mat @ [1, 0, 0] = local_dir
    #
    # In visualizer: tilt rotates around Y by -angle, pan rotates around Z
    # After tilt t: [cos(t), 0, sin(t)]
    # After pan p: [cos(t)*cos(p), cos(t)*sin(p), sin(t)]
    #
    # Matching to local_dir = [lx, ly, lz]:
    # sin(t) = lz -> t = asin(lz)
    # cos(t)*sin(p) = ly, cos(t)*cos(p) = lx -> p = atan2(ly, lx)

    lx, ly, lz = local_dir

    # Calculate tilt angle
    # Clamp lz to [-1, 1] to avoid asin domain errors
    lz_clamped = max(-1.0, min(1.0, lz))
    tilt_rad = math.asin(lz_clamped)
    tilt_degrees = math.degrees(tilt_rad)

    # Calculate pan angle
    cos_tilt = math.cos(tilt_rad)
    if abs(cos_tilt) < 0.001:
        # Beam is pointing straight up or down, pan is undefined
        pan_degrees = 0.0
    else:
        pan_rad = math.atan2(ly, lx)
        pan_degrees = math.degrees(pan_rad)

    # Clamp to fixture's range
    half_pan = pan_range / 2
    half_tilt = tilt_range / 2
    pan_degrees = max(-half_pan, min(half_pan, pan_degrees))
    tilt_degrees = max(-half_tilt, min(half_tilt, tilt_degrees))

    return pan_degrees, tilt_degrees


def pan_tilt_fraction(degrees: float, full_range: float,
                      inverted: bool = False) -> float:
    """An angle (0 = centre) as a fraction of the axis' travel, 0..1:
    the ONE angle -> DMX mapping (docs/yoke-export-parity-plan.md,
    "centre convention", 2026-11-23). ``degrees / full_range + 0.5``,
    mirrored when ``inverted``, clamped to the travel. Every encoder
    scales it to its channel: :func:`pan_tilt_to_dmx16` to 0..65535,
    :func:`pan_tilt_to_dmx` to the coarse byte, utils/yoke.solver_aim_dmx
    to solver DMX units. The decode everywhere (the arbiter, the 3D
    view, real 16-bit heads) is its inverse, (coarse * 256 + fine) /
    65535, so the centre is 32767.5 and the ends are 0 and 65535."""
    half = full_range / 2
    normalized = degrees / half if half > 0 else 0.0
    if inverted:
        normalized = -normalized
    normalized = max(-1.0, min(1.0, normalized))
    return (normalized + 1.0) / 2.0


def dmx_to_degrees(value: float, full_range: float) -> float:
    """Inverse of the one mapping for a value in 8-bit DMX units (a
    coarse byte with the fraction of a step, ``(coarse * 256 + fine) /
    256``): the 16-bit decode, ``(value * 256 / 65535 - 0.5) *
    full_range``. A raw DMX pan or tilt (a manual movement block's) means
    what the wire and the 3D view make of it."""
    return (float(value) * 256.0 / 65535.0 - 0.5) * full_range


def pan_tilt_to_dmx(
    pan_degrees: float, tilt_degrees: float,
    pan_range: float = 540.0, tilt_range: float = 270.0,
    pan_inverted: bool = False, tilt_inverted: bool = False
) -> Tuple[int, int]:
    """
    Convert pan/tilt angles to whole 8-bit DMX bytes (0-255), for an
    axis without a fine channel.

    The byte is the one whose 16-bit decode (``coarse * 256 / 65535``,
    fine 0: the arbiter, the 3D view) lands nearest the angle: the
    travel fraction (:func:`pan_tilt_fraction`) times 65535 / 256,
    rounded, at most 255. Centre (0 degrees) is 128. Before 2026-11-23
    this was ``int(127 + n * 127)`` (centre 127, travel 0..254), a
    second convention that put every solved aim up to 4.2 degrees short
    on a 540 degree pan.

    Args:
        pan_degrees: Pan angle in degrees (0 = center)
        tilt_degrees: Tilt angle in degrees (0 = center)
        pan_range: Total pan range in degrees
        tilt_range: Total tilt range in degrees
        pan_inverted: Whether pan direction is inverted
        tilt_inverted: Whether tilt direction is inverted

    Returns:
        Tuple of (pan_dmx, tilt_dmx) values in range 0-255
    """
    pan_f = pan_tilt_fraction(pan_degrees, pan_range, pan_inverted)
    tilt_f = pan_tilt_fraction(tilt_degrees, tilt_range, tilt_inverted)
    return (min(255, round(pan_f * 65535 / 256.0)),
            min(255, round(tilt_f * 65535 / 256.0)))


def pan_tilt_to_dmx16(
    pan_degrees: float, tilt_degrees: float,
    pan_range: float = 540.0, tilt_range: float = 270.0,
    pan_inverted: bool = False, tilt_inverted: bool = False
) -> Tuple[int, int, int, int]:
    """Convert pan/tilt angles to 16-bit DMX (coarse + fine bytes).

    The 8-bit :func:`pan_tilt_to_dmx` quantizes a 540-degree pan to
    ~2.1 degrees per step (~18 cm at a 5 m throw); fixtures with fine
    channels resolve ~0.008 degrees. Consumers decode the standard way,
    value16 = coarse * 256 + fine (the visualizer's MovementComponent
    and real 16-bit fixtures alike): the travel fraction
    (:func:`pan_tilt_fraction`) times 65535, rounded.

    Returns:
        (pan_coarse, pan_fine, tilt_coarse, tilt_fine), each 0-255.
    """
    pan16 = round(pan_tilt_fraction(pan_degrees, pan_range,
                                    pan_inverted) * 65535)
    tilt16 = round(pan_tilt_fraction(tilt_degrees, tilt_range,
                                     tilt_inverted) * 65535)
    return pan16 >> 8, pan16 & 0xFF, tilt16 >> 8, tilt16 & 0xFF


# REMOVED 2026-07-12: get_rotation_matrix / get_beam_direction /
# get_fill_direction / is_fixture_pointing_down. They built a THIRD
# rotation convention (ZYX with yaw around a Z-up axis, plus a hidden
# base rotation added on top of the caller's angles) that contradicted
# the one the visualizer and calculate_pan_tilt actually use, and no
# production code called them - only their own tests did. They are the
# reason the mounting presets were never noticed to be wrong. Use
# fixture_rotation_matrix and the pan/tilt solve (calculate_pan_tilt)
# instead. REMOVED 2026-11-21: beam_direction_stage, the pan/tilt-HOME
# beam direction that pinned the wrong 2026-07-12 preset table; a
# preset is a body orientation, judged only by the closed-loop aim
# (test_orientation.py::TestAimingEndToEnd).
