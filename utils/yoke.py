# utils/yoke.py
"""Solver -> real-fixture yoke conversion, applied at the DMX OUTPUT
boundary (found on hardware 2026-07-13).

Two yoke models are in play:

- The app's SOLVER (utils/orientation.calculate_pan_tilt) and the
  procedural chassis: beam +X at home, pan about local Z, tilt about
  local Y - the beam at tilt centre is PERPENDICULAR to the pan axis.
- A REAL moving head, and the GDTF geometry chain that mirrors it: pan
  about the mount's vertical axis, tilt about the head's axis, beam
  ALONG the pan axis at tilt centre.

Feeding solver-convention pan/tilt straight to a real head aims it
elsewhere - a straight-down target comes out horizontal (90 deg off,
measured on the bench). The VISUALIZER already converts on its render
side (visualizer/renderer/gdtf_mesh_chassis via solver_to_gdtf_axes),
which is why it looked right while the wire did not.

This module lets the OutputArbiter apply that same conversion to the
packets bound for the PHYSICAL node only. The internal DMX stays
solver-convention, so the visualizer (which converts in its own
renderer), the embedded preview and every test consume it unchanged -
and the rig ends up matching the visualizer. EVERY mover with a
resolvable definition is converted (see fixture_yoke): GDTF fixtures
via their own geometry chain, .qxf-only fixtures via a synthetic
standard yoke, because real heads are built the same way regardless of
definition format. The .qxw EXPORT applies the same conversion at
generation time (utils/to_xml, 2026-07-13) so QLC+ playback aims like
native output.
"""

import logging
from typing import Dict, NamedTuple, Optional, Tuple

from utils.orientation import (
    calculate_pan_tilt,
    pan_tilt_to_dmx,
    pan_tilt_to_dmx16,
)

logger = logging.getLogger(__name__)


class WirePanTilt(NamedTuple):
    """One mover's pan/tilt bytes on the wire, coarse and fine. A fine
    of None (export only) means the channel is not written."""
    pan: int
    pan_fine: Optional[int]
    tilt: int
    tilt_fine: Optional[int]


def solver_to_gdtf_axes(pan_deg: float, tilt_deg: float,
                        flipped: bool = True) -> Tuple[float, float]:
    """Map solver-convention pan/tilt onto the real (GDTF-chain) yoke
    axes. Thin re-export of the renderer's pure function so output-side
    callers have a GL-free import site (the target lives in the
    renderer package for the render side; it imports only numpy)."""
    from visualizer.renderer.gdtf_draw_plan import (
        solver_to_gdtf_axes as _impl,
    )
    return _impl(pan_deg, tilt_deg, flipped)


# (manufacturer, model, mode) -> (convert, flipped). Only answers for a
# RESOLVED definition are stored: a lookup that found no definition is
# retried (cheap, the library memoizes the miss until its next clear), so
# a definition that lands mid-session (GDTF autopull, Share download) is
# picked up. utils.fixture_library.invalidate_fixture_caches clears it.
_YOKE_CACHE: Dict[Tuple[str, str, str], Tuple[bool, bool]] = {}


def clear_yoke_cache() -> None:
    """Drop the yoke and physical-range lookups (fixture files changed)."""
    _YOKE_CACHE.clear()
    _PHYSICAL_RANGES_CACHE.clear()


def fixture_yoke(manufacturer: str, model: str,
                 mode: str) -> Tuple[bool, bool]:
    """``(convert, flipped)`` for a fixture identity.

    EVERY mover gets the real-yoke conversion on the wire - real moving
    heads are built the same way regardless of definition format:

    - GDTF definition: ``flipped`` comes from the geometry chain's
      authoring posture (hanging-authored tree), so the conversion
      matches the exact file the visualizer renders.
    - .qxf-only definition (no geometry tree): the fixture is brought
      to the GDTF standard with a SYNTHETIC yoke - the hanging-authored
      branch, the one verified against real hardware (bench protocol
      2026-07-13). Fixtures whose real DMX direction differs need the
      per-fixture invert flags (future work), same as on any console.

    ``convert`` is False only when no definition resolves at all (the
    caller additionally gates on the map having pan+tilt channels, so
    non-movers never reach the conversion).

    Cached by identity once the definition resolves; the lazy imports
    keep the DMX thread clear of the renderer package until a mover is
    actually on the wire.
    """
    key = (manufacturer, model, mode)
    cached = _YOKE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from utils.fixture_library import get_definition
        defn = get_definition(manufacturer, model)
    except Exception:
        logger.debug("Fixture definition lookup failed for the yoke", exc_info=True)
        return (False, False)
    if defn is None:
        return (False, False)
    try:
        if getattr(defn, "gdtf", None) is None:
            result = (True, True)   # synthetic standard yoke for .qxf
        else:
            from visualizer.renderer.gdtf_draw_plan import build_draw_plan
            plan = build_draw_plan(defn.gdtf, mode)
            result = (True, bool(getattr(plan, "flipped", False)))
    except Exception:
        # A resolved definition whose chain cannot be built: cached like
        # a success, so the 44 Hz output loop does not rebuild it every
        # frame; the next invalidation retries it.
        logger.debug("GDTF yoke chain could not be built", exc_info=True)
        result = (False, False)
    _YOKE_CACHE[key] = result
    return result


# lru_cache-compatible alias: callers and tests clear with
# fixture_yoke.cache_clear().
fixture_yoke.cache_clear = _YOKE_CACHE.clear


# (manufacturer, model) -> (pan_range, tilt_range); like _YOKE_CACHE,
# only resolved definitions are stored.
_PHYSICAL_RANGES_CACHE: Dict[Tuple[str, str], Tuple[float, float]] = {}


#: Pan/tilt travel (degrees) when a definition declares none.
DEFAULT_PAN_RANGE = 540.0
DEFAULT_TILT_RANGE = 270.0


def definition_ranges(fixture_def) -> Tuple[float, float]:
    """(pan_range, tilt_range) of a definition dict (the legacy shape,
    FixtureDefinition.to_legacy_dict): its <Physical><Focus> travel,
    with the historical defaults when a value is absent or 0. The ONE
    rule for the ranges: native output's FixtureChannelMap reads its
    ranges through it, and the export's movement path converts with
    it from the same dict (docs/yoke-export-parity-plan.md)."""
    physical = (fixture_def or {}).get('physical') or {}
    return (float(physical.get('pan_max') or 0.0) or DEFAULT_PAN_RANGE,
            float(physical.get('tilt_max') or 0.0) or DEFAULT_TILT_RANGE)


def _physical_ranges(manufacturer: str, model: str) -> Tuple[float, float]:
    """(pan_range, tilt_range) from the library definition's
    <Physical><Focus>, with the historical 540/270 defaults when absent
    or zero: :func:`definition_ranges` for callers that hold no
    definition dict."""
    key = (manufacturer, model)
    cached = _PHYSICAL_RANGES_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from utils.fixture_library import get_definition
        defn = get_definition(manufacturer, model)
        pan = float(getattr(defn, "pan_max", 0.0) or 0.0)
        tilt = float(getattr(defn, "tilt_max", 0.0) or 0.0)
    except Exception:
        logger.debug("Fixture definition lookup failed; default pan/tilt ranges", exc_info=True)
        return (DEFAULT_PAN_RANGE, DEFAULT_TILT_RANGE)
    result = (pan or DEFAULT_PAN_RANGE, tilt or DEFAULT_TILT_RANGE)
    if defn is not None:
        _PHYSICAL_RANGES_CACHE[key] = result
    return result


_physical_ranges.cache_clear = _PHYSICAL_RANGES_CACHE.clear


def physical_ranges(manufacturer: str, model: str) -> Tuple[float, float]:
    """Public accessor for the definition's physical pan/tilt travel
    (utils/movement_migration.py decodes stored solver DMX with it)."""
    return _physical_ranges(manufacturer, model)


def export_aim_wire(fixture, config, target: Tuple[float, float, float],
                    fixture_def=None,
                    fine_channels: Tuple[bool, bool] = (False, False),
                    pan_and_tilt: bool = True) -> WirePanTilt:
    """A static aim for the .qxw EXPORT (preset scenes, the Virtual
    Console's XY pad presets) as the wire bytes native output sends:
    exactly what the Live POSITION pool puts on the node for a mover
    aimed at ``target`` (docs/yoke-export-parity-plan.md, Stage 2).

    Native's position claim (live_layer.aim_fixture_at_position)
    aims with :func:`live_layer.aim_point_dmx16` at the channel map's
    ranges (the :func:`definition_ranges` of ``fixture_def``; the
    library definition's when None) and writes coarse plus fine; the
    arbiter's hardware pass then converts the frame with
    :func:`wire_pan_tilt`. This calls the same two functions.
    ``fine_channels`` says, per axis, whether the mode has the fine
    channel: without it the wire decodes the coarse byte alone and the
    result carries no fine byte. ``pan_and_tilt`` False (a mode with
    only one of the two) skips the hardware pass, like the arbiter."""
    from utils.artnet.live_layer import aim_point_dmx16
    pan_range, tilt_range = (definition_ranges(fixture_def)
                             if fixture_def else
                             _physical_ranges(fixture.manufacturer,
                                              fixture.model))
    pan_c, pan_f, tilt_c, tilt_f = aim_point_dmx16(
        config, fixture, target, pan_range, tilt_range)
    pan_fine = pan_f if fine_channels[0] else None
    tilt_fine = tilt_f if fine_channels[1] else None
    convert, flipped = fixture_yoke(fixture.manufacturer, fixture.model,
                                    getattr(fixture, "current_mode", ""))
    invert_pan = bool(getattr(fixture, "invert_pan", False))
    invert_tilt = bool(getattr(fixture, "invert_tilt", False))
    if not pan_and_tilt or not (convert or invert_pan or invert_tilt):
        return WirePanTilt(pan_c, pan_fine, tilt_c, tilt_fine)
    wire = wire_pan_tilt(pan_c, pan_fine, tilt_c, tilt_fine,
                         pan_range, tilt_range, flipped, convert=convert,
                         invert_pan=invert_pan, invert_tilt=invert_tilt)
    return WirePanTilt(wire.pan, None if pan_fine is None else wire.pan_fine,
                       wire.tilt,
                       None if tilt_fine is None else wire.tilt_fine)


def degrees_out_of_reach(fixture, config,
                         target: Tuple[float, float, float]) -> float:
    """How many degrees the real head stops short of ``target``, a point
    on the stage: 0 when its pan and tilt get there. The 3D view shows a
    beam that arrives either way. Also 0 for a fixture without a known
    yoke, nobody can tell there."""
    from config.models import primary_group
    from utils.orientation import calculate_pan_tilt
    convert, flipped = fixture_yoke(fixture.manufacturer, fixture.model,
                                    getattr(fixture, "current_mode", ""))
    if not convert:
        return 0.0
    group = primary_group(config, fixture)
    mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
    # A full turn, so the solve does not hide what is missing.
    pan, tilt = solver_to_gdtf_axes(*calculate_pan_tilt(
        fixture.x, fixture.y, fixture.get_effective_z(group), *target,
        mounting=mounting, yaw=yaw, pitch=pitch, roll=roll,
        pan_range=360.0, tilt_range=360.0), flipped)
    pan_range, tilt_range = _physical_ranges(fixture.manufacturer,
                                             fixture.model)
    # From 360 degrees of pan on every direction is inside; below, the wire
    # keeps the principal pose (DMXManager._pan_reference).
    return max(0.0, abs(tilt) - tilt_range / 2.0, abs(pan) - pan_range / 2.0)


def solver_aim_dmx(pan_deg: float, tilt_deg: float, pan_range: float,
                   tilt_range: float,
                   fine_channels: Tuple[bool, bool] = (False, False)
                   ) -> Tuple[float, float]:
    """A solved aim (degrees) in SOLVER DMX units, as a movement block
    carries it (DMXManager._movement_target, the export's
    movement_solver_at; docs/yoke-export-parity-plan.md, Stage 4 and
    the centre convention entry of 2026-11-23).

    The one mapping (utils/orientation.pan_tilt_fraction), per axis:
    where the mode has the fine channel, the 16-bit encode
    (:func:`pan_tilt_to_dmx16`, the Live POSITION pool's) divided by
    256, so :func:`solver_dmx16` of it writes exactly that encode and
    the wire's decode lands on the solved angle within half a 16-bit
    step; on an axis without the fine channel, :func:`pan_tilt_to_dmx`'s
    whole byte, the one the decode puts nearest the angle."""
    pan8, tilt8 = pan_tilt_to_dmx(pan_deg, tilt_deg, pan_range, tilt_range)
    pan_c, pan_f, tilt_c, tilt_f = pan_tilt_to_dmx16(
        pan_deg, tilt_deg, pan_range, tilt_range)
    values = []
    for whole, coarse, fine_byte, fine in (
            (pan8, pan_c, pan_f, fine_channels[0]),
            (tilt8, tilt_c, tilt_f, fine_channels[1])):
        values.append((coarse * 256 + fine_byte) / 256.0 if fine
                      else float(whole))
    return values[0], values[1]


def export_solver_aim_dmx(fixture, fixture_z: float,
                          target: Tuple[float, float, float],
                          mounting: str, yaw: float, pitch: float,
                          roll: float,
                          ranges: Optional[Tuple[float, float]] = None,
                          fine_channels: Tuple[bool, bool] = (False, False)
                          ) -> Tuple[float, float]:
    """SOLVER-convention pan/tilt for a spot aim at the definition's
    physical ranges - NO yoke conversion: :func:`solver_aim_dmx`, the
    whole 8-bit byte on an axis without a fine channel, the 16-bit
    encode where ``fine_channels`` says the mode has one.

    The export's movement-sequence path builds its shape math on this
    (offsets in solver DMX space, exactly like the native renderer),
    then converts EACH STEP through :func:`convert_solver_dmx`
    (static aims go through :func:`export_aim_wire`). ``ranges`` are the
    :func:`definition_ranges` of the definition dict the caller holds
    (the library definition's when None)."""
    pan_range, tilt_range = ranges or _physical_ranges(
        fixture.manufacturer, fixture.model)
    pan_deg, tilt_deg = calculate_pan_tilt(
        fixture_x=fixture.x, fixture_y=fixture.y, fixture_z=fixture_z,
        target_x=target[0], target_y=target[1], target_z=target[2],
        mounting=mounting, yaw=yaw, pitch=pitch, roll=roll,
        pan_range=pan_range, tilt_range=tilt_range)
    return solver_aim_dmx(pan_deg, tilt_deg, pan_range, tilt_range,
                          fine_channels)


def solver_dmx16(value: float) -> Tuple[int, int]:
    """A solver-convention pan or tilt (8-bit DMX units, a float) as
    the (coarse, fine) bytes native output writes for it
    (DMXManager._write_movement, docs/yoke-export-parity-plan.md
    Stage 4): the value clamped to 0..255 at 16 bits, ``value * 256``
    truncated. The coarse byte is ``int(value)``, what the movement
    wrote before Stage 4; the fine byte is the fraction, in 1/256 of a
    coarse step. A mode without the fine channel gets the coarse byte
    alone."""
    v16 = int(max(0.0, min(255.0, float(value))) * 256.0)
    return v16 >> 8, v16 & 0xFF


def _solver_bytes(pan_dmx: float, tilt_dmx: float,
                  fine_channels: Tuple[bool, bool]):
    """(pan, pan fine, tilt, tilt fine) native's frame holds for a
    solver pair: :func:`solver_dmx16` per axis, a fine of None where
    the mode has no fine channel."""
    pan_c, pan_f = solver_dmx16(pan_dmx)
    tilt_c, tilt_f = solver_dmx16(tilt_dmx)
    return (pan_c, pan_f if fine_channels[0] else None,
            tilt_c, tilt_f if fine_channels[1] else None)


def convert_solver_dmx(fixture, pan_dmx: float, tilt_dmx: float,
                       ranges: Optional[Tuple[float, float]] = None,
                       fine_channels: Tuple[bool, bool] = (False, False),
                       pan_reference=None) -> WirePanTilt:
    """A SOLVER-convention pan/tilt pair -> the wire bytes for the .qxw
    export's movement steps: exactly what native output puts on the
    node for the same solver pair (docs/yoke-export-parity-plan.md,
    Stages 1 and 4).

    Native writes the solver value at 16 bits (DMXManager._write_movement
    through :func:`solver_dmx16`: the coarse byte, and the fine byte
    where the mode has the fine channel), and the arbiter's hardware
    pass converts the frame with :func:`wire_pan_tilt`. This does the
    same: the same split, then the same function, at ``ranges`` (the
    :func:`definition_ranges` of the definition dict native's channel
    map reads; the library definition's when None). ``fine_channels``
    says, per axis, whether the mode has the fine channel; the result
    carries a fine byte exactly there. ``pan_reference`` is the
    movement block's track (pan and tilt) at this instant, as native's
    frame carries it to the arbiter (Stage 3, the tilt-flip alias).

    A fixture the arbiter does not rewrite (no resolvable yoke chain
    and no inversion) passes through as native's own bytes, coarse and
    (where the mode has it) fine."""
    pan_in, pan_fine, tilt_in, tilt_fine = _solver_bytes(
        pan_dmx, tilt_dmx, fine_channels)
    convert, flipped = fixture_yoke(fixture.manufacturer, fixture.model,
                                    getattr(fixture, "current_mode", ""))
    invert_pan = bool(getattr(fixture, "invert_pan", False))
    invert_tilt = bool(getattr(fixture, "invert_tilt", False))
    if not (convert or invert_pan or invert_tilt):
        return WirePanTilt(pan_in, pan_fine, tilt_in, tilt_fine)
    pan_range, tilt_range = ranges or _physical_ranges(
        fixture.manufacturer, fixture.model)
    wire = wire_pan_tilt(pan_in, pan_fine, tilt_in, tilt_fine,
                         pan_range, tilt_range, flipped, convert=convert,
                         invert_pan=invert_pan, invert_tilt=invert_tilt,
                         pan_reference=pan_reference)
    return WirePanTilt(wire.pan, None if pan_fine is None else wire.pan_fine,
                       wire.tilt,
                       None if tilt_fine is None else wire.tilt_fine)


def _byte(buf, fmap, offsets) -> Optional[int]:
    """The byte at a channel's first offset, or None when the channel
    is absent or lies outside the universe."""
    if not offsets:
        return None
    _, ch = fmap.get_absolute_address(offsets[0])
    if not 0 <= ch < 512:
        return None
    return buf[ch]


def _write(buf, fmap, offsets, value: int) -> None:
    for offset in offsets or ():
        _, ch = fmap.get_absolute_address(offset)
        if 0 <= ch < 512:
            buf[ch] = value


def _invert16(coarse: int, fine: int) -> Tuple[int, int]:
    value = 65535 - (coarse * 256 + fine)
    return (value >> 8) & 0xFF, value & 0xFF


def _decode16(coarse: Optional[int], fine: Optional[int],
              rng: float) -> float:
    """Coarse(+fine) bytes -> degrees from centre (16-bit decode). A
    coarse channel outside the universe reads as the centre, 0."""
    if coarse is None:
        return 0.0
    return ((coarse * 256 + (fine or 0)) / 65535.0 - 0.5) * rng


def solver_wire_pose(pan_dmx: float, tilt_dmx: float,
                     fine_channels: Tuple[bool, bool],
                     pan_range: float, tilt_range: float,
                     flipped: bool) -> Tuple[float, float]:
    """The principal real-yoke pose (pan -180 to 180, tilt; degrees)
    native's wire gives a solver pair: split like
    DMXManager._write_movement (:func:`solver_dmx16`, the fine byte
    where ``fine_channels`` says the mode has one), decoded, converted.
    The sample a block's track (utils/pan_track) is built from."""
    pan_in, pan_fine, tilt_in, tilt_fine = _solver_bytes(
        pan_dmx, tilt_dmx, fine_channels)
    return solver_to_gdtf_axes(
        _decode16(pan_in, pan_fine, pan_range),
        _decode16(tilt_in, tilt_fine, tilt_range), flipped)


def wire_pan_tilt(pan_coarse: Optional[int], pan_fine: Optional[int],
                  tilt_coarse: Optional[int], tilt_fine: Optional[int],
                  pan_range: float, tilt_range: float, flipped: bool,
                  convert: bool = True, invert_pan: bool = False,
                  invert_tilt: bool = False,
                  pan_reference=None) -> WirePanTilt:
    """One mover's solver-convention pan/tilt bytes -> the bytes the
    physical node gets: the per-mover arithmetic of the arbiter's
    hardware pass (apply_yoke_to_universe), pure, so the .qxw export
    converts with the SAME code (docs/yoke-export-parity-plan.md).

    The input decodes as 16 bits, coarse * 256 + fine (a fine of None
    reads 0, a coarse of None, a channel outside the universe, reads as
    the centre). ``convert`` runs the real-yoke conversion
    (solver_to_gdtf_axes, then a 16-bit encode at the ranges; an axis
    whose fine is None gets :func:`pan_tilt_to_dmx`'s nearest whole
    byte); without it the bytes pass through. The per-fixture DMX direction
    inversion (v1.5a) then mirrors the 16-bit value.

    ``pan_reference`` (the movement block's track at this instant,
    utils/pan_track) picks which of the equivalent poses the yoke gets.
    A :class:`utils.pan_track.YokeReference` (pan, tilt; degrees) picks
    the pose nearest it among the pan plus or minus whole turns and the
    tilt-flipped pose, pan turned half round with the tilt mirrored
    (:func:`utils.pan_track.yoke_alias`), all inside the travel; a bare
    number picks among the whole-turn pan values only
    (:func:`utils.pan_track.pan_alias`). None keeps the principal pose,
    pan -180 to 180 (producers without a block)."""
    if convert:
        pan_solver = _decode16(pan_coarse, pan_fine, pan_range)
        tilt_solver = _decode16(tilt_coarse, tilt_fine, tilt_range)
        pan_g, tilt_g = solver_to_gdtf_axes(pan_solver, tilt_solver,
                                            flipped)
        if isinstance(pan_reference, (int, float)):
            from utils.pan_track import pan_alias
            pan_g = pan_alias(pan_g, pan_reference, pan_range / 2.0)
        elif pan_reference is not None:
            from utils.pan_track import yoke_alias
            pan_g, tilt_g = yoke_alias(pan_g, tilt_g, pan_reference,
                                       pan_range / 2.0, tilt_range / 2.0)
        pan_c, pan_f, tilt_c, tilt_f = pan_tilt_to_dmx16(
            pan_g, tilt_g, pan_range, tilt_range)
        if pan_fine is None or tilt_fine is None:
            # An axis without the fine channel gets the whole byte the
            # decode puts nearest the angle (pan_tilt_to_dmx, the one
            # mapping), not the 16-bit encode's coarse byte, which
            # truncates (docs/yoke-export-parity-plan.md, centre
            # convention review).
            pan8, tilt8 = pan_tilt_to_dmx(pan_g, tilt_g, pan_range,
                                          tilt_range)
            if pan_fine is None:
                pan_c, pan_f = pan8, 0
            if tilt_fine is None:
                tilt_c, tilt_f = tilt8, 0
    else:
        pan_c, pan_f = pan_coarse or 0, pan_fine or 0
        tilt_c, tilt_f = tilt_coarse or 0, tilt_fine or 0
    if invert_pan:
        pan_c, pan_f = _invert16(pan_c, pan_f)
    if invert_tilt:
        tilt_c, tilt_f = _invert16(tilt_c, tilt_f)
    return WirePanTilt(pan_c, pan_f, tilt_c, tilt_f)


def apply_yoke_to_universe(buf: bytearray, fmap, flipped: bool,
                           convert: bool = True,
                           invert_pan: bool = False,
                           invert_tilt: bool = False,
                           pan_reference=None) -> None:
    """In place: rewrite one mover's pan/tilt (coarse + fine) in a
    universe buffer from solver convention to the real yoke, then apply
    the per-fixture DMX direction inversion (v1.5a: a head whose
    physical rotation runs opposite to its definition). ``convert=False``
    skips the yoke math (no resolvable chain) but still inverts. No-op
    if the map has no pan/tilt channels. The arithmetic is
    :func:`wire_pan_tilt`; ``pan_reference`` is its alias reference."""
    if not (fmap.pan_channels and fmap.tilt_channels):
        return
    wire = wire_pan_tilt(
        _byte(buf, fmap, fmap.pan_channels),
        _byte(buf, fmap, fmap.pan_fine_channels),
        _byte(buf, fmap, fmap.tilt_channels),
        _byte(buf, fmap, fmap.tilt_fine_channels),
        fmap.pan_range, fmap.tilt_range, flipped, convert=convert,
        invert_pan=invert_pan, invert_tilt=invert_tilt,
        pan_reference=pan_reference)
    _write(buf, fmap, fmap.pan_channels, wire.pan)
    _write(buf, fmap, fmap.pan_fine_channels, wire.pan_fine)
    _write(buf, fmap, fmap.tilt_channels, wire.tilt)
    _write(buf, fmap, fmap.tilt_fine_channels, wire.tilt_fine)
