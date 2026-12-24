# unified_sequence.py
# Functions for creating unified QLC+ sequences that combine all effect types

import bisect
import contextvars
import functools
import logging
import math
import xml.etree.ElementTree as ET
from typing import List, Dict, Any, Optional, Tuple
from config.models import primary_group
from utils.effects_utils import get_channels_by_property, find_closest_color_dmx
from utils.export_memo import kept
from utils.matrix_grid import (
    head_grid, lane_grid, lane_surface, segment_channels,
)
from utils.shutter import shutter_values_to_export
from utils.to_xml.sequence_loop import MIN_STEP_DURATION_MS, find_loop
from utils.to_xml.step_fades import collapse_linear_runs
from utils.pan_track import blend_references
from utils.timeline_sampling import (
    CHANNEL_CLASSES, DEFAULT_CLASS, LERP, SCALE, SUBLANE_ATTRS,
    LaneSublanePlan, active_layers, blend_channels, block_ramps,
    clamp_ramps, find_overlaps, fold_contributions, round_half_up,
)
from effects import (
    MOVEMENT_REGISTRY, DimmerContext, MovementContext, parse_speed,
)
from effects.content import (PICTURE, TEXT, TEXT_PIXELS_PER_BEAT,
                             look_content, look_moves)
from effects.spread import head_place, run_dimmer
from effects.timing import movement_seconds_per_bar, movement_total_cycles

logger = logging.getLogger(__name__)


def _map_rgb_to_color_wheel(r: int, g: int, b: int) -> int:
    """
    Map RGB color to closest color wheel position.
    Returns DMX value (0-255) for the color wheel channel.

    Common color wheel mapping (approximate):
    - White/Open: 0-10
    - Red: 11-21
    - Orange: 22-32
    - Yellow: 33-53
    - Green: 54-74
    - Cyan/Light Blue: 75-95
    - Blue: 96-116
    - Magenta/Purple: 117-137
    - Pink: 138-158
    """
    # Define common colors on a typical color wheel with their RGB values
    wheel_colors = [
        (255, 255, 255, 5),    # White
        (255, 0, 0, 16),       # Red
        (255, 127, 0, 27),     # Orange
        (255, 255, 0, 43),     # Yellow
        (0, 255, 0, 64),       # Green
        (0, 255, 255, 85),     # Cyan
        (0, 0, 255, 106),      # Blue
        (255, 0, 255, 127),    # Magenta
        (255, 0, 127, 148),    # Pink
    ]

    # Find closest color by Euclidean distance
    min_distance = float('inf')
    closest_value = 5  # Default to white

    for wr, wg, wb, dmx_value in wheel_colors:
        distance = ((r - wr) ** 2 + (g - wg) ** 2 + (b - wb) ** 2) ** 0.5
        if distance < min_distance:
            min_distance = distance
            closest_value = dmx_value

    return closest_value


# A sequence with more steps than this becomes a loop of one period when
# the block repeats (sequence_loop.find_loop). Not a limit: other blocks
# get every step their effects need, however long they are. With fewer
# steps the steps beat with the effect, and a strobe exports as steady
# light.
LOOP_ABOVE_STEPS = 512

# A look moves every pixel in every step, so its steps are the largest there
# are: it becomes a loop whenever it can. The looks that only drift do with
# fewer steps. A slow look takes more steps to a beat, or its steps show as
# stairs: none is longer than at speed 1 in 60 BPM.
LOOK_STEPS_PER_BEAT = 10
DRIFT_STEPS_PER_BEAT = 5
DRIFTING_LOOKS = ("gradient", "rainbow", "picture")


def _time_range(blocks: List) -> Tuple[float, int]:
    """(start in seconds, length in milliseconds) of the blocks."""
    start_time = min(b.start_time for b in blocks)
    end_time = max(b.end_time for b in blocks)
    return start_time, int((end_time - start_time) * 1000)


def _step_count(dimmer_blocks: List, movement_blocks: List, bpm: float,
                total_duration_ms: int, duration: float,
                colour_blocks: List = (), surface=None) -> int:
    """How many steps the fastest effect needs over the whole time range
    (``duration`` in seconds; the steps are equally long). ``surface``: the
    grid the looks run over (lane_surface), for the width of a picture."""
    # Determine the step resolution based on the fastest effect
    # Movement effects need ~24 steps/second for smooth motion
    # Dimmer effects typically need 1-8 steps per beat

    MAX_STEPS_PER_SECOND = 24

    # Calculate steps needed for movement effects (highest resolution)
    movement_steps_needed = 0
    for block in movement_blocks:
        if block.effect_type != "static":
            # Dynamic movement needs many steps
            movement_steps_needed = max(movement_steps_needed, int(duration * MAX_STEPS_PER_SECOND))
        else:
            # Static movement only needs 1 step
            movement_steps_needed = max(movement_steps_needed, 1)

    # Calculate steps needed for dimmer effects
    # We need to calculate the minimum step interval required across all effects
    # then apply that to the total duration
    min_step_interval_ms = total_duration_ms  # Start with max (will be reduced)
    ms_per_beat = 60000 / bpm

    for block in dimmer_blocks:
        speed_mult = parse_speed(block.effect_speed)

        # Calculate the step interval needed for this effect type
        if block.effect_type == "static":
            # Static effects only need steps where a block begins or
            # ends (_cut_at_block_edges)
            pass
        elif block.effect_type == "strobe":
            # One step per on and off phase. The strobe counts in seconds
            # (2 Hz at speed 1), not in beats.
            step_interval = 250.0 / speed_mult
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        elif block.effect_type in ("stroke", "throb"):
            # Stroke and throb need fine steps to show the per-beat decay
            # At minimum, 8 steps per stroke cycle for decent decay curve
            stroke_cycle_ms = ms_per_beat / speed_mult  # one beat per stroke
            step_interval = stroke_cycle_ms / 8  # 8 steps per stroke for smooth decay
            step_interval = max(step_interval, MIN_STEP_DURATION_MS)
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        elif block.effect_type in ("ping_pong", "random_stroke", "chase"):
            # Ping pong, random stroke, and chase have smooth animations that need fine steps
            # Similar to stroke, use 8-10 steps per fixture transition for smooth animation
            beat_ms = ms_per_beat / speed_mult  # one beat per fixture
            step_interval = beat_ms / 10  # 10 steps per beat for smooth animation
            step_interval = max(step_interval, MIN_STEP_DURATION_MS)
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        elif block.effect_type in ("pulse", "wave", "heartbeat", "fade", "cascade"):
            # Smooth animated effects need fine steps for visual quality
            # Use ~16 steps per bar for smooth sine waves, the heartbeat
            # pattern and the fade / cascade ramps
            bar_ms = ms_per_beat * 4  # Assuming 4/4 time
            cycle_ms = bar_ms / speed_mult
            step_interval = cycle_ms / 16  # 16 steps per cycle
            step_interval = max(step_interval, MIN_STEP_DURATION_MS)
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        elif block.effect_type == "sparkle":
            # Sparkle needs ~2 samples per sparkle transition for smooth interpolation
            # Sparkle step duration = 200ms / speed_mult; sample at half that
            step_interval = (0.1 / speed_mult) * 1000  # 100ms / speed_mult
            step_interval = max(step_interval, MIN_STEP_DURATION_MS)
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        elif block.effect_type == "waterfall":
            # Waterfall needs fine steps to capture smooth drift animation
            # Same resolution as ping_pong: 10 steps per beat
            beat_ms_wf = ms_per_beat / speed_mult
            step_interval = beat_ms_wf / 10
            step_interval = max(step_interval, MIN_STEP_DURATION_MS)
            min_step_interval_ms = min(min_step_interval_ms, step_interval)
        else:
            # Other effects
            # One step per beat is usually sufficient
            step_interval = ms_per_beat / speed_mult
            min_step_interval_ms = min(min_step_interval_ms, step_interval)

    look_steps = 0
    for block in colour_blocks:
        speed = parse_speed(block.effect_speed) \
            if getattr(block, "look", "") and look_moves(block) else 0
        if speed > 0:
            # Steps that turn out alike are merged later
            per_beat = DRIFT_STEPS_PER_BEAT if block.look in DRIFTING_LOOKS \
                else LOOK_STEPS_PER_BEAT
            beat_ms = ms_per_beat / speed
            steps = max(per_beat,
                        math.ceil(beat_ms * per_beat / 1000 - 1e-6))
            if block.look == TEXT:      # jumps from pixel to pixel
                steps = TEXT_PIXELS_PER_BEAT
            elif block.look == PICTURE and surface is not None:
                # A step for each column at least, or some never show
                held = look_content(block, surface.rows, surface.cols)
                if held.cycle_beats:
                    steps = max(steps, held.rgb.shape[1] / held.cycle_beats)
            step_interval = beat_ms / steps
            # Rounded up, so a block of whole beats has whole steps in each
            look_steps = max(look_steps, math.ceil(duration * 1000 / max(
                step_interval, MIN_STEP_DURATION_MS) - 1e-6))

    # Ensure minimum step interval is reasonable
    min_step_interval_ms = max(min_step_interval_ms, MIN_STEP_DURATION_MS)

    # Calculate dimmer steps needed based on total duration and minimum interval
    dimmer_steps_needed = int(total_duration_ms / min_step_interval_ms) if min_step_interval_ms > 0 else 1

    # Use the maximum steps needed
    total_steps = max(movement_steps_needed, dimmer_steps_needed, look_steps, 1)

    # No step shorter than the minimum
    max_steps = int(total_duration_ms / MIN_STEP_DURATION_MS)
    total_steps = min(total_steps, max_steps)
    total_steps = max(total_steps, 1)
    return total_steps


def calculate_unified_step_grid(
    dimmer_blocks: List,
    colour_blocks: List,
    movement_blocks: List,
    special_blocks: List,
    bpm: float,
    signature: str = "4/4",
    surface=None
) -> Tuple[List[float], int]:
    """
    Calculate a unified step timing grid that covers all effect blocks.

    Uses the highest resolution needed (movement effects typically need more steps).

    Args:
        dimmer_blocks: List of DimmerBlock objects
        colour_blocks: List of ColourBlock objects
        movement_blocks: List of MovementBlock objects
        special_blocks: List of SpecialBlock objects
        bpm: Beats per minute
        signature: Time signature (e.g., "4/4")
        surface: The grid the looks run over (lane_surface), if any

    Returns:
        Tuple of (step_times_ms, step_duration_ms):
            step_times_ms: List of step start times in milliseconds
            step_duration_ms: Duration of each step in milliseconds
    """
    # Find the overall time range
    all_blocks = dimmer_blocks + colour_blocks + movement_blocks + special_blocks
    if not all_blocks:
        return [], 0

    start_time, total_duration_ms = _time_range(all_blocks)

    if total_duration_ms <= 0:
        return [], 0

    total_steps = _step_count(
        dimmer_blocks, movement_blocks, bpm, total_duration_ms,
        max(b.end_time for b in all_blocks) - start_time, colour_blocks,
        surface)

    # Calculate step duration
    step_duration_ms = total_duration_ms // total_steps
    step_duration_ms = max(step_duration_ms, MIN_STEP_DURATION_MS)

    # Recalculate total steps based on step duration
    total_steps = total_duration_ms // step_duration_ms

    # Generate step times
    step_times_ms = []
    for i in range(total_steps):
        step_times_ms.append(int(start_time * 1000) + i * step_duration_ms)

    return step_times_ms, step_duration_ms


def _dimmer_context(
    active_block,
    time_s: float,
    fixture_idx: int,
    total_fixtures: int,
    bpm: float,
    fixture_name: str,
    num_segments: int = 1,
    is_segmented: bool = False
) -> DimmerContext:
    """The DimmerContext the native renderer builds for the same block
    and instant (utils/artnet/dmx_manager._apply_dimmer_block), so the
    export samples the very effect functions that go on the wire."""
    return DimmerContext(
        time_in_block=time_s - active_block.start_time,
        block_duration=active_block.end_time - active_block.start_time,
        intensity=active_block.intensity,
        speed_multiplier=parse_speed(active_block.effect_speed),
        bpm=bpm,
        fixture_index=fixture_idx,
        total_fixtures=total_fixtures,
        num_segments=num_segments,
        fixture_name=fixture_name,
        block_start_time=active_block.start_time,
        is_segmented=is_segmented,
        direction=getattr(active_block, 'direction', 'down'),
        chase_scope=getattr(active_block, 'chase_scope', 'fixture'),
        phase_offset_per_fixture=getattr(
            active_block, 'phase_offset_per_fixture', False),
        build_fraction=getattr(active_block, 'build_fraction', 0.7),
    )


def _dimmer_dmx(intensity: float, factor: float = 1.0,
                max_intensity: int = 255) -> int:
    """One dimmer byte, quantised ONCE like the native renderer
    (DMXManager._apply_dimmer_result writes ``int(block.intensity *
    factor)``): the block level times the effect factor, truncated.
    A group export intensity below 255 (no native equivalent) scales the
    LEVEL first, so the export plays exactly like the block dimmed to
    ``intensity * max_intensity / 255``; at the default 255 the
    expression is native's. The export used to truncate the level before
    scaling it, so a fractional level (every autogen demo) came out one
    value below native wherever the effect factor was below 1 (D15)."""
    if max_intensity != 255:
        intensity = intensity * max_intensity / 255
    return int(intensity * factor)


_COLOUR_SEGMENT_PRESETS = ("IntensityRed", "IntensityGreen",
                           "IntensityBlue", "IntensityWhite")

# The keys native playback files a fixture's dimmer channels under, in
# its order (FixtureChannelMap.dimmer_channels): both dimmer presets and
# the "Intensity" GROUP, which catches an intensity channel without a
# preset (the MagicBlade R's "Color Presets Dimmer").
DIMMER_CHANNEL_KEYS = ("IntensityMasterDimmer", "IntensityDimmer",
                       "Intensity")


def dimmer_channels(channels_dict) -> List[dict]:
    """Every dimmer channel of a fixture, in native order, each channel
    once: the export drives all of them, like native playback."""
    return kept("dimmers", (channels_dict,), (),
                lambda: _find_dimmer_channels(channels_dict))


def _find_dimmer_channels(channels_dict) -> List[dict]:
    seen, out = set(), []
    for key in DIMMER_CHANNEL_KEYS:
        for ch in channels_dict.get(key, ()):
            if ch['channel'] not in seen:
                seen.add(ch['channel'])
                out.append(ch)
    return out


def _segmented_dimmer_plan(fixture, channels_dict, active_block, time_s,
                           fixture_idx, total_fixtures, bpm, max_intensity,
                           grid=None):
    """How a dimmer effect lands on a segmented fixture, mirroring the
    native renderer's classification and result handling
    (utils/artnet/dmx_manager._apply_dimmer_block / _apply_dimmer_result).

    Returns ``(segment_factors, master_override, dimmer_per_channel)``:

    - colour-segmented bar: ``segment_factors`` scales each segment's
      colour channels and ``master_override`` is the dimmer value (the
      block level); a scalar result is spread over the segments on
      PIXELBAR / BAR only, like native;
    - dimmer-only segments (sunstrips): ``dimmer_per_channel`` holds one
      value per dimmer channel;
    - anything else: all three None, the per-fixture path applies.
    """
    if active_block is None:
        return None, None, None
    fixture_type = getattr(fixture, "type", "") or ""
    dimmers = dimmer_channels(channels_dict)
    if fixture_type not in ("PIXELBAR", "BAR", "SUNSTRIP"):
        return _multi_dimmer_plan(fixture, len(dimmers), active_block,
                                  time_s, fixture_idx, total_fixtures,
                                  bpm, max_intensity, grid)
    has_color_segments = bool(channels_dict.get("IntensityRed")
                              or channels_dict.get("IntensityWhite"))
    if not (has_color_segments or len(dimmers) > 1):
        return None, None, None

    if has_color_segments:
        num_segments = max(max(len(channels_dict.get(p, []))
                               for p in _COLOUR_SEGMENT_PRESETS), 1)
    else:
        num_segments = len(dimmers)
    ctx = _dimmer_context(active_block, time_s, fixture_idx, total_fixtures,
                          bpm, fixture.name, num_segments=num_segments,
                          is_segmented=True)
    segments = None
    if grid is not None:
        segments = segment_channels(
            [[ch['channel'] for ch in channels]
             for channels in ([channels_dict.get(p, [])
                               for p in _COLOUR_SEGMENT_PRESETS]
                              if has_color_segments else [dimmers])],
            num_segments)
    result = run_dimmer(active_block, ctx, grid, segments)
    level = active_block.intensity
    master = _dimmer_dmx(level, 1.0, max_intensity)

    if result.segment_intensities is not None:
        if has_color_segments:
            return list(result.segment_intensities), master, None
        return None, None, [_dimmer_dmx(level, f, max_intensity)
                            for f in result.segment_intensities]
    if has_color_segments and fixture_type in ("PIXELBAR", "BAR"):
        return [result.intensity_multiplier] * num_segments, master, None
    if has_color_segments:
        # SUNSTRIP-typed fixture with colour cells and a scalar result:
        # native takes the regular per-fixture path.
        return None, None, None
    value = _dimmer_dmx(level, result.intensity_multiplier, max_intensity)
    return None, None, [value] * len(dimmers)


def _multi_dimmer_plan(fixture, num_channels, active_block, time_s,
                       fixture_idx, total_fixtures, bpm, max_intensity,
                       grid=None):
    """A NON-segmented fixture with several dimmer channels (a master
    plus an intensity-group channel): native runs the effect with one
    segment per dimmer channel and writes each channel its own value
    (sparkle), the block level past the list, or the scalar result on
    all of them. One channel: None, the per-fixture path applies."""
    if num_channels <= 1:
        return None, None, None
    ctx = _dimmer_context(active_block, time_s, fixture_idx, total_fixtures,
                          bpm, fixture.name, num_segments=num_channels)
    result = run_dimmer(active_block, ctx, grid)
    level = active_block.intensity
    if result.segment_intensities is not None:
        factors = list(result.segment_intensities)[:num_channels]
        factors += [1.0] * (num_channels - len(factors))
        return None, None, [_dimmer_dmx(level, f, max_intensity)
                            for f in factors]
    value = _dimmer_dmx(level, result.intensity_multiplier, max_intensity)
    return None, None, [value] * num_channels


def sample_dimmer_at_time(
    time_s: float,
    dimmer_blocks: List,
    fixture_idx: int,
    total_fixtures: int,
    step_idx: int,
    total_steps: int,
    bpm: float = 120.0,
    max_intensity: int = 255,
    fixture_name: Optional[str] = None,
    grid=None,
) -> Optional[int]:
    """
    Sample the dimmer intensity at a given time.

    The effect itself comes from effects.DIMMER_REGISTRY, the same
    functions the native renderer puts on the wire, evaluated for a
    non-segmented fixture (pixel-bar segments are handled in
    build_unified_step).

    Args:
        time_s: Time in seconds
        dimmer_blocks: List of DimmerBlock objects
        fixture_idx: Index of this fixture in the group (for per-fixture effects)
        total_fixtures: Total number of fixtures in the group
        step_idx: Current step index (for animated effects)
        total_steps: Total number of steps
        bpm: Beats per minute for timing calculations
        max_intensity: Maximum intensity for this group (0-255), scales proportionally
        fixture_name: Fixture name; seeds the random effects (sparkle)
            exactly like native playback. Falls back to the index.
        grid: The lane's grid (utils/matrix_grid.lane_grid), if any

    Returns:
        Intensity value (0-255) or None if no dimmer block at this time
    """
    # Find the dimmer block at this time
    active_block = None
    for block in dimmer_blocks:
        if block.start_time <= time_s < block.end_time:
            active_block = block
            break

    if not active_block:
        return None

    if fixture_name is None:
        fixture_name = f"fixture_{fixture_idx}"
    ctx = _dimmer_context(active_block, time_s, fixture_idx, total_fixtures,
                          bpm, fixture_name)
    result = run_dimmer(active_block, ctx, grid)
    # A non-segmented fixture with one dimmer channel: the native
    # renderer uses the first per-channel intensity when an effect
    # (sparkle) returns a list.
    if result.segment_intensities:
        multiplier = result.segment_intensities[0]
    else:
        multiplier = result.intensity_multiplier
    return _dimmer_dmx(active_block.intensity, multiplier, max_intensity)


def _solver_aim(config, fixture, target, ranges=None,
                fine=(False, False)):
    """:func:`_find_solver_aim`, once per lamp and target. A lamp on a
    plane has a new target in every step, so those are not kept."""
    return kept("aim", (config, fixture), (target, ranges, fine),
                lambda: _find_solver_aim(config, fixture, target, ranges,
                                         fine))


def _find_solver_aim(config, fixture, target, ranges=None,
                     fine=(False, False)):
    """Solver-convention aim at a world target, real ranges (``ranges``
    from the definition dict, see movement_wire): the whole 8-bit byte,
    the 16-bit encode on an axis whose mode has the fine channel
    (``fine``, :func:`_wire_fine`; utils/yoke.solver_aim_dmx)."""
    from utils.yoke import export_solver_aim_dmx
    group = primary_group(config, fixture)
    mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
    fixture_z = fixture.get_effective_z(group)
    return export_solver_aim_dmx(fixture, fixture_z, target,
                                 mounting, yaw, pitch, roll, ranges=ranges,
                                 fine_channels=fine)


def movement_ranges(fixture_def):
    """The pan/tilt ranges native output uses for a fixture: the
    definition dict's, by the one rule (utils/yoke.definition_ranges);
    None without a dict (the library definition's then)."""
    if not fixture_def:
        return None
    from utils.yoke import definition_ranges
    return definition_ranges(fixture_def)


def _wire_fine(channels_dict):
    """Per axis, whether the mode has the fine channel, so native's
    movement writes a fine byte there (DMXManager._write_movement,
    Stage 4)."""
    channels_dict = channels_dict or {}
    return tuple(bool(channels_dict.get(preset))
                 for preset in ("PositionPanFine", "PositionTiltFine"))


def movement_wire(fixture, pan: float, tilt: float, fixture_def=None,
                  channels_dict=None, pan_reference=None):
    """A solver-space (pan, tilt) -> the wire bytes (WirePanTilt: coarse
    and fine) native output sends for it (utils/yoke.convert_solver_dmx
    at the definition dict's ranges). A mode with fine channels
    converts with the fine byte native's movement writes there (the
    solver value's fraction, utils/yoke.solver_dmx16) and gets its fine
    bytes back; without ``channels_dict`` no fine channel is known.
    ``pan_reference`` is the block's pan track at this instant
    (:func:`movement_pan_reference`), which picks the pan alias."""
    from utils.yoke import convert_solver_dmx
    return convert_solver_dmx(fixture, pan, tilt,
                              ranges=movement_ranges(fixture_def),
                              fine_channels=_wire_fine(channels_dict),
                              pan_reference=pan_reference)


#: The export's pan tracks (utils/pan_track), by figure content.
_PAN_TRACKS = None


def movement_pan_reference(time_s: float, active_block, fixture_idx: int,
                           total_fixtures: int, bpm: float = 120.0,
                           config: Any = None, fixture: Any = None,
                           fixture_def: Any = None,
                           channels_dict: Any = None):
    """The movement block's track (a utils/pan_track.YokeReference,
    pan and tilt) at ``time_s`` for one fixture
    (docs/yoke-export-parity-plan.md, Stage 3 and the tilt-flip alias):
    what native's
    DMXManager._pan_reference hands the arbiter for the same frame,
    built by the same utils/pan_track code from this module's solver
    positions. None where native has none: no fixture, no yoke chain,
    not both pan and tilt channels, or a pan travel under 360 degrees."""
    from utils.pan_track import cycle_position, track_reference
    track = kept("pan track", (active_block, config, fixture, fixture_def,
                               channels_dict),
                 (fixture_idx, total_fixtures, bpm),
                 lambda: _movement_pan_track(
                     active_block, fixture_idx, total_fixtures, bpm, config,
                     fixture, fixture_def, channels_dict))
    if track is None:
        return None
    return track_reference(track, cycle_position(
        *movement_phase(time_s, active_block, bpm)))


def _movement_pan_track(active_block, fixture_idx, total_fixtures, bpm,
                        config, fixture, fixture_def, channels_dict):
    """The block's whole track for one fixture, or None."""
    global _PAN_TRACKS
    from utils.pan_track import PanTrackCache, figure_key
    from utils.yoke import (
        _physical_ranges, fixture_yoke, solver_wire_pose)
    if fixture is None:
        return None
    if channels_dict is not None and not (
            channels_dict.get("PositionPan")
            and channels_dict.get("PositionTilt")):
        return None
    ranges = movement_ranges(fixture_def) or _physical_ranges(
        fixture.manufacturer, fixture.model)
    half_range = ranges[0] / 2.0
    if half_range < 180.0:
        return None
    convert, flipped = fixture_yoke(fixture.manufacturer, fixture.model,
                                    getattr(fixture, "current_mode", ""))
    if not convert:
        return None
    if _PAN_TRACKS is None:
        _PAN_TRACKS = PanTrackCache()
    fine = _wire_fine(channels_dict)
    _, total_cycles = movement_phase(active_block.start_time, active_block,
                                     bpm)
    plane = None
    if getattr(active_block, 'target_plane_name', None) and config:
        plane = _stage_planes_for(config).get(active_block.target_plane_name)
    key = figure_key(active_block, fixture, config, fixture_idx,
                     total_fixtures, total_cycles, plane,
                     (tuple(ranges), flipped, fine))

    def principal_at(x):
        pan, tilt = movement_solver_at(
            x, 1.0, active_block, fixture_idx, total_fixtures,
            config=config, fixture=fixture, ranges=movement_ranges(
                fixture_def), fine=fine)
        return solver_wire_pose(pan, tilt, fine, ranges[0], ranges[1],
                                flipped)

    return _PAN_TRACKS.track(
        key, principal_at, total_cycles, half_range,
        static=active_block.effect_type == "static")


# Stage planes of the sequence being written, by config id.
_SEQUENCE_PLANES = contextvars.ContextVar("sequence_planes", default=None)


def _planes_once(write_sequence):
    """The steps of one sequence share the stage planes. Not longer: they
    follow the stage size and the fixture heights, so a second export
    must not see those of the first."""
    @functools.wraps(write_sequence)
    def wrapper(*args, **kwargs):
        token = _SEQUENCE_PLANES.set({})
        try:
            return write_sequence(*args, **kwargs)
        finally:
            _SEQUENCE_PLANES.reset(token)
    return wrapper


def _stage_planes_for(config):
    """Stage planes by name for world-space movement export, computed
    fresh outside a sequence (compute_stage_planes walks the whole rig,
    so its steps share them, see _planes_once)."""
    kept = _SEQUENCE_PLANES.get()
    if kept is not None and id(config) in kept:
        return kept[id(config)]
    from autogen.spatial import compute_stage_planes
    planes = {plane.name: plane for plane in compute_stage_planes(config)}
    if kept is not None:
        kept[id(config)] = planes
    return planes


def _solver_shape_position(t, progress, total_cycles, active_block,
                           center_pan, center_tilt,
                           pan_amplitude, tilt_amplitude,
                           fixture_idx, total_fixtures):
    """The movement shape in solver DMX space (shared by the
    centre-based paths and, normalized, by the world-plane path):
    effects.MOVEMENT_REGISTRY, the same shape functions the native
    renderer puts on the wire. Unknown shapes park on the centre."""
    ctx = MovementContext(
        t=t, progress=progress, total_cycles=total_cycles,
        center_pan=center_pan, center_tilt=center_tilt,
        pan_amplitude=pan_amplitude, tilt_amplitude=tilt_amplitude,
        fixture_index=fixture_idx, total_fixtures=total_fixtures,
        phase_offset_enabled=active_block.phase_offset_enabled,
        phase_offset_degrees=active_block.phase_offset_degrees,
        lissajous_ratio=active_block.lissajous_ratio,
    )
    shape_fn = MOVEMENT_REGISTRY.get(active_block.effect_type,
                                     MOVEMENT_REGISTRY["static"])
    result = shape_fn(ctx)
    return result.pan, result.tilt


def sample_movement_at_time(
    time_s: float,
    movement_blocks: List,
    fixture_idx: int,
    total_fixtures: int,
    step_idx: int,
    total_steps: int,
    bpm: float = 120.0,
    signature: str = "4/4",
    config: Any = None,
    fixture: Any = None,
    fixture_def: Any = None,
    channels_dict: Any = None,
) -> Optional[Tuple[int, int]]:
    """
    Sample the pan/tilt position at a given time: the coarse bytes of
    :func:`sample_movement_wire`.

    Args:
        time_s: Time in seconds
        movement_blocks: List of MovementBlock objects
        fixture_idx: Index of this fixture in the group
        total_fixtures: Total number of fixtures in the group
        step_idx: Current step index
        total_steps: Total number of steps
        bpm: Beats per minute for timing calculations
        signature: Time signature (e.g., "4/4")
        config: Configuration object (for spot lookup)
        fixture: Fixture object (for position and orientation)

    Returns:
        Tuple of (pan, tilt) values (0-255) or None if no movement block at this time
    """
    wire = sample_movement_wire(
        time_s, movement_blocks, fixture_idx, total_fixtures, bpm,
        config=config, fixture=fixture, fixture_def=fixture_def,
        channels_dict=channels_dict)
    if wire is None:
        return None
    return (wire[0], wire[2])


def sample_movement_wire(time_s: float, movement_blocks: List,
                         fixture_idx: int, total_fixtures: int,
                         bpm: float = 120.0, config: Any = None,
                         fixture: Any = None, fixture_def: Any = None,
                         channels_dict: Any = None, grid=None):
    """The movement block at ``time_s`` as wire bytes, (pan, pan_fine,
    tilt, tilt_fine) with a fine of None where none is written, or None
    when no block plays. ``grid``: the lane's
    utils/matrix_grid.head_grid, if any."""
    # Find the movement block at this time
    active_block = None
    for block in movement_blocks:
        if block.start_time <= time_s < block.end_time:
            active_block = block
            break

    if not active_block:
        return None

    fixture_idx, total_fixtures = head_place(
        active_block, grid, fixture_idx, total_fixtures)
    pan, tilt = movement_solver_position(
        time_s, active_block, fixture_idx, total_fixtures, bpm,
        config=config, fixture=fixture,
        ranges=movement_ranges(fixture_def),
        fine=_wire_fine(channels_dict))

    # Convert the finished solver-space step to the fixture's real
    # yoke - the per-step equivalent of the arbiter's hardware pass,
    # with the block's pan alias (Stage 3).
    if fixture is not None:
        reference = movement_pan_reference(
            time_s, active_block, fixture_idx, total_fixtures, bpm,
            config=config, fixture=fixture, fixture_def=fixture_def,
            channels_dict=channels_dict)
        return movement_wire(fixture, pan, tilt, fixture_def,
                             channels_dict, pan_reference=reference)
    return (int(pan), None, int(tilt), None)


def movement_solver_position(time_s: float, active_block, fixture_idx: int,
                             total_fixtures: int, bpm: float = 120.0,
                             config: Any = None,
                             fixture: Any = None,
                             ranges=None,
                             fine=(False, False)) -> Tuple[float, float]:
    """One movement block's (pan, tilt) at ``time_s`` in SOLVER DMX
    space, clamped to the block's limits and NOT yet converted to the
    real yoke: what DMXManager._movement_target computes natively. The
    crossfade (docs/timeline-ramps-plan.md D3, D10) interpolates these
    floats across layers before the single conversion. ``fine`` says,
    per axis, whether the mode has the fine channel (:func:`_wire_fine`):
    there a target aim carries its 16-bit encode, as natively (Stage 4,
    centre convention)."""
    progress, total_cycles = movement_phase(time_s, active_block, bpm)
    return movement_solver_at(progress, total_cycles, active_block,
                              fixture_idx, total_fixtures, config=config,
                              fixture=fixture, ranges=ranges, fine=fine)


def movement_phase(time_s: float, active_block,
                   bpm: float = 120.0) -> Tuple[float, float]:
    """(progress, total_cycles) of a movement block at ``time_s``, as
    DMXManager._movement_phase computes them natively."""
    speed_mult = parse_speed(active_block.effect_speed)

    # Movement counts in beats (4 per bar unit) whatever the meter, the
    # same rule native playback uses (effects.timing); ``signature`` no
    # longer changes the cycle rate.
    seconds_per_bar = movement_seconds_per_bar(bpm)

    # Calculate time within block
    block_duration = active_block.end_time - active_block.start_time
    time_in_block = time_s - active_block.start_time

    # Calculate relative position for progress (0 to 1)
    progress = time_in_block / block_duration if block_duration > 0 else 0

    # Shared movement rate (matches ArtNet preview + shows_to_xml export).
    total_cycles = movement_total_cycles(block_duration, seconds_per_bar, speed_mult)
    return progress, total_cycles


def movement_solver_at(progress: float, total_cycles: float, active_block,
                       fixture_idx: int, total_fixtures: int,
                       config: Any = None, fixture: Any = None,
                       ranges=None,
                       fine=(False, False)) -> Tuple[float, float]:
    """movement_solver_position at a given progress and cycle count
    (the shapes depend on their product only, the cycle position; the
    pan track samples a figure through it)."""
    # Check if we have a target spot - if so, calculate pan/tilt to point at it
    spot = None
    if active_block.target_spot_name and config and fixture and hasattr(config, 'spots'):
        spot = config.spots.get(active_block.target_spot_name)
    point = getattr(active_block, 'target_point', None)
    if spot:
        # Aim with the solver at the definition's real ranges,
        # UNCONVERTED: the shape math below runs in solver DMX
        # space (exactly like the native renderer), and the WHOLE
        # step converts to the real yoke at the end
        # (convert_solver_dmx) - so QLC+ playback traces the same
        # figure the app and the rig do. Before 2026-07-13 only
        # the centre was converted and the pattern oscillated in
        # solver space around it, a mixed frame that traced the
        # wrong figure on a real head.
        pan_dmx, tilt_dmx = _solver_aim(
            config, fixture, (spot.x, spot.y, spot.z), ranges, fine)

        # Use calculated values as center position
        center_pan = float(pan_dmx)
        center_tilt = float(tilt_dmx)
    elif point and config and fixture:
        # Ad-hoc world point (v1.5a): a spot without a name. A spot
        # NAME this config does not know (a morphed show carrying rig
        # A's names) falls through to here too, like the native
        # renderer (plane > spot > point > manual).
        pan_dmx, tilt_dmx = _solver_aim(
            config, fixture, (point[0], point[1], point[2]), ranges, fine)
        center_pan = float(pan_dmx)
        center_tilt = float(tilt_dmx)
    else:
        # No target spot, use manual values
        center_pan = active_block.pan
        center_tilt = active_block.tilt
    pan_amplitude = active_block.pan_amplitude
    tilt_amplitude = active_block.tilt_amplitude
    pan_min = active_block.pan_min
    pan_max = active_block.pan_max
    tilt_min = active_block.tilt_min
    tilt_max = active_block.tilt_max

    # Calculate phase offset for this fixture (t-based shapes; the
    # polygon shapes apply it from progress inside the registry)
    if active_block.phase_offset_enabled and total_fixtures > 1:
        fixture_phase = (fixture_idx * active_block.phase_offset_degrees) * math.pi / 180.0
    else:
        fixture_phase = 0.0

    # Calculate angle based on progress and total cycles
    t = 2 * math.pi * total_cycles * progress + fixture_phase

    # World-space plane rendering (v1.5a: export parity with the native
    # renderer, which has had this path since the plane work): the shape
    # runs NORMALIZED, its offsets land on the plane in metres, and each
    # step's world target aims per fixture at the real ranges. Takes
    # priority over spot/point/manual centres, matching dmx_manager.
    plane = None
    if getattr(active_block, 'target_plane_name', None) and config and fixture:
        plane = _stage_planes_for(config).get(active_block.target_plane_name)
    if plane is not None:
        norm_pan, norm_tilt = _solver_shape_position(
            t, progress, total_cycles, active_block,
            127.5, 127.5, 50.0, 50.0, fixture_idx, total_fixtures)
        u_offset = (norm_pan - 127.5) / 50.0
        v_offset = (norm_tilt - 127.5) / 50.0
        # Same DMX-units -> metres convention as the native renderer.
        amplitude_meters = active_block.pan_amplitude / 20.0
        target = tuple(
            plane.point[i]
            + u_offset * amplitude_meters * plane.u_axis[i]
            + v_offset * amplitude_meters * plane.v_axis[i]
            for i in range(3))
        pan, tilt = (float(v) for v in _find_solver_aim(
            config, fixture, target, ranges, fine))
    else:
        pan, tilt = _solver_shape_position(
            t, progress, total_cycles, active_block,
            center_pan, center_tilt, pan_amplitude, tilt_amplitude,
            fixture_idx, total_fixtures)

    # Apply clipping to boundaries (solver DMX space, like the native
    # renderer's clamp).
    pan = max(pan_min, min(pan_max, pan))
    tilt = max(tilt_min, min(tilt_max, tilt))
    return pan, tilt


def sample_colour_at_time(
    time_s: float,
    colour_blocks: List
) -> Optional[Dict[str, float]]:
    """
    Sample the color values at a given time.

    The emitter values come back UNQUANTISED, as the block stores them:
    the native renderer mixes white in and scales pixel-bar segments on
    the stored values and truncates once at the write, so the export
    does too (D15).

    Args:
        time_s: Time in seconds
        colour_blocks: List of ColourBlock objects

    Returns:
        Dict with color values or None if no colour block at this time
    """
    # Find the colour block at this time
    active_block = None
    for block in colour_blocks:
        if block.start_time <= time_s < block.end_time:
            active_block = block
            break

    if not active_block:
        return None

    return {
        'red': active_block.red,
        'green': active_block.green,
        'blue': active_block.blue,
        'white': active_block.white,
        'amber': active_block.amber,
        'cyan': active_block.cyan,
        'magenta': active_block.magenta,
        'yellow': active_block.yellow,
        'uv': active_block.uv,
        'lime': active_block.lime,
        'color_wheel': active_block.color_wheel_position
    }


def sample_special_at_time(
    time_s: float,
    special_blocks: List
) -> Optional[Dict[str, Any]]:
    """
    Sample the special effect values at a given time.

    Args:
        time_s: Time in seconds
        special_blocks: List of SpecialBlock objects

    Returns:
        Dict with special values or None if no special block at this time
    """
    # Find the special block at this time
    active_block = None
    for block in special_blocks:
        if block.start_time <= time_s < block.end_time:
            active_block = block
            break

    if not active_block:
        return None

    return {
        'gobo_index': active_block.gobo_index,
        'gobo_rotation': int(active_block.gobo_rotation),
        'focus': int(active_block.focus),
        'zoom': int(active_block.zoom),
        'prism_enabled': active_block.prism_enabled,
        'prism_rotation': int(active_block.prism_rotation)
    }


# Every channel preset the step builder reads, per fixture.
_ALL_PRESETS = [
    "PositionPan", "PositionPanFine", "PositionTilt", "PositionTiltFine",
    "IntensityMasterDimmer", "IntensityDimmer", "Intensity",
    "IntensityRed", "IntensityGreen", "IntensityBlue", "IntensityWhite",
    "IntensityAmber", "IntensityCyan", "IntensityMagenta", "IntensityYellow", "IntensityUV",
    "IntensityLime",
    "ColorMacro", "ColorWheel", "Colour",  # Colour is group name for color wheel channels
    "GoboWheel", "Gobo", "GoboIndex",
    "GoboWheelRotation", "GoboRotation",
    "BeamFocusNearFar", "BeamFocusFarNear",
    "BeamZoomSmallBig", "BeamZoomBigSmall",
    "Prism", "PrismRotation",
    "ShutterStrobeSlowFast", "ShutterStrobeFastSlow",
    "SpeedPanTiltSlowFast", "SpeedPanTiltFastSlow"
]


def _all_channels(fixture_def, mode_name) -> Dict[str, List[dict]]:
    """``get_channels_by_property`` for ``_ALL_PRESETS``. Kept once more by
    itself: the general memo would hash the 36 names for each question."""
    return kept("all", (fixture_def,), (mode_name,),
                lambda: get_channels_by_property(fixture_def, mode_name,
                                                 _ALL_PRESETS))


# Sentinel: "derive it from the blocks" (vs an explicit None override).
_DERIVE = object()


def _look_layers(config, fixtures: List, fixture_definitions: Dict,
                 layers: List[Tuple[Any, float]], time_s: float, bpm: float):
    """(LookPlan, [(its picture at ``time_s`` or None for a plain colour,
    weight)]) of the colour layers of a lane, or None when none of them is a
    look (docs/matrix-plan.md, stage 4). The plan and what is read from it
    are those of the native output (DMXManager._apply_looks)."""
    if not any(getattr(block, "look", "") for block, _ in layers):
        return None
    from utils.artnet.dmx_manager import FixtureChannelMap, add_channel_map
    from utils.artnet.look_writer import lane_look_plan
    held = _SEQUENCE_PLANES.get()
    key = ("look", id(fixtures))
    plan = (held or {}).get(key)
    if plan is None:
        maps: Dict[str, Any] = {}
        for fixture in fixtures:
            fixture_def = fixture_definitions.get(
                f"{fixture.manufacturer}_{fixture.model}")
            if fixture_def:
                add_channel_map(maps, FixtureChannelMap(
                    fixture, fixture_def, config))
        plan = lane_look_plan(config, fixtures, maps)
        if held is not None:
            held[key] = plan
    return plan, [(plan.sample_block(block, time_s, bpm)
                   if block.look else None, weight)
                  for block, weight in layers]


def _undimmed_level(dimmer_value, master, per_channel, segments):
    """DMXManager's undimmed_level, from what the export has: the level of
    a fixture without a dimmer, for a look."""
    if segments is not None:
        return [master / 255.0 * factor for factor in segments]
    return [(per_channel[0] if per_channel else dimmer_value) / 255.0]


def _dim_by_look(dimmer: List[Tuple[int, int]], looks, number: int,
                 colour) -> List[Tuple[int, int]]:
    """The dimmer channels with the brightness of the look on them. A
    channel in ``colour`` is no dimmer, whatever its group says."""
    plan, shown = looks
    light = plan.fixture_light(shown, number)
    return [(channel, round_half_up(value * light.get(channel, 1.0)))
            for channel, value in dimmer if channel not in colour]


def _active_block(blocks: List, time_s: float):
    """The first block playing at ``time_s``, or None."""
    for block in blocks:
        if block.start_time <= time_s < block.end_time:
            return block
    return None


def _colour_channels(block, channels_dict, fixture_def):
    """([(channel, value, number among its colour)], [(wheel channel,
    value)]) of a colour block on one kind of fixture, the values as the
    block stores them."""
    colour_values = sample_colour_at_time(block.start_time, [block])
    emitters, wheel = [], []
    has_rgb_channels = any(
        preset in channels_dict for preset in ["IntensityRed", "IntensityGreen", "IntensityBlue"]
    )
    # Check for color wheel - can be ColorMacro, ColorWheel preset, or Colour group
    has_color_wheel = any(
        preset in channels_dict for preset in ["ColorMacro", "ColorWheel", "Colour"]
    )

    # Apply RGB channels if fixture has them
    if has_rgb_channels:
        # Check if fixture has a white channel
        has_white_channel = "IntensityWhite" in channels_dict

        # Get base color values
        red_val = colour_values.get('red', 0)
        green_val = colour_values.get('green', 0)
        blue_val = colour_values.get('blue', 0)
        white_val = colour_values.get('white', 0)

        # RGBW to RGB conversion: if fixture has no white channel,
        # add the white value to R, G, B to approximate the color
        if not has_white_channel and white_val > 0:
            red_val = min(255, red_val + white_val)
            green_val = min(255, green_val + white_val)
            blue_val = min(255, blue_val + white_val)
            white_val = 0  # Clear white since we've converted it

        color_mappings = [
            ("IntensityRed", red_val),
            ("IntensityGreen", green_val),
            ("IntensityBlue", blue_val),
            ("IntensityWhite", white_val),
            ("IntensityAmber", colour_values.get('amber', 0)),
            ("IntensityCyan", colour_values.get('cyan', 0)),
            ("IntensityMagenta", colour_values.get('magenta', 0)),
            ("IntensityYellow", colour_values.get('yellow', 0)),
            ("IntensityUV", colour_values.get('uv', 0)),
            ("IntensityLime", colour_values.get('lime', 0)),
        ]

        for preset, value in color_mappings:
            for segment, ch in enumerate(channels_dict.get(preset, ())):
                emitters.append((ch['channel'], value, segment))

    # Color wheel - for fixtures with color wheel channel
    if has_color_wheel:
        color_wheel = colour_values.get('color_wheel', 0)

        # If fixture has color wheel but no RGB, convert RGB to color wheel position
        # using the fixture's actual color capabilities
        if not has_rgb_channels and color_wheel == 0:
            # Convert RGB values to hex color string
            r = int(colour_values.get('red', 255))
            g = int(colour_values.get('green', 255))
            b = int(colour_values.get('blue', 255))
            hex_color = f"#{r:02X}{g:02X}{b:02X}"

            # Use fixture-specific color wheel mapping
            matched_color = kept(
                "wheel", (channels_dict, fixture_def), (hex_color,),
                lambda: find_closest_color_dmx(channels_dict, hex_color,
                                               fixture_def))
            if matched_color is not None:
                color_wheel = matched_color
            else:
                # Fall back to generic mapping if fixture has no color capabilities
                color_wheel = _map_rgb_to_color_wheel(r, g, b)

        color_channels_set = set()  # Track which channels we've already set
        for preset in ["ColorMacro", "ColorWheel", "Colour"]:
            if preset in channels_dict:
                for ch in channels_dict[preset]:
                    ch_num = ch['channel']
                    if ch_num not in color_channels_set:
                        wheel.append((ch_num, color_wheel))
                        color_channels_set.add(ch_num)
                break
    return emitters, wheel


def _special_channels(block, channels_dict):
    """[(channel, value)] of a special block on one kind of fixture."""
    special_values = sample_special_at_time(block.start_time, [block])
    pairs = []
    # Gobo
    gobo_value = min(255, special_values.get('gobo_index', 0) * 25)
    for preset in ["GoboWheel", "Gobo", "GoboIndex"]:
        if preset in channels_dict:
            for ch in channels_dict[preset]:
                pairs.append((ch['channel'], gobo_value))
            break

    # Gobo rotation
    gobo_rot = special_values.get('gobo_rotation', 0)
    for preset in ["GoboWheelRotation", "GoboRotation"]:
        if preset in channels_dict:
            for ch in channels_dict[preset]:
                pairs.append((ch['channel'], gobo_rot))
            break

    # Focus
    focus = special_values.get('focus', 127)
    for preset in ["BeamFocusNearFar", "BeamFocusFarNear"]:
        if preset in channels_dict:
            for ch in channels_dict[preset]:
                pairs.append((ch['channel'], focus))
            break

    # Zoom
    zoom = special_values.get('zoom', 127)
    for preset in ["BeamZoomSmallBig", "BeamZoomBigSmall"]:
        if preset in channels_dict:
            for ch in channels_dict[preset]:
                pairs.append((ch['channel'], zoom))
            break

    # Prism
    prism_value = 128 if special_values.get('prism_enabled', False) else 0
    if "Prism" in channels_dict:
        for ch in channels_dict["Prism"]:
            pairs.append((ch['channel'], prism_value))
    return pairs


def _fixture_parts(
    fixture, fixture_def, channels_dict, time_s: float,
    global_fixture_idx: int, total_fixtures_for_effects: int,
    dimmer_blocks: List, colour_blocks: List, movement_blocks: List,
    special_blocks: List, step_idx: int, total_steps: int,
    bpm: float, signature: str, config: Any, max_intensity: int,
    segment_factors=_DERIVE, movement_values=_DERIVE, grid=None, looks=None,
    heads=None,
) -> Tuple[Dict[str, List[Tuple[int, Any]]], Optional[List[float]]]:
    """One fixture's channel writes at ``time_s``, by sublane part:
    ``{"movement" | "dimmer" | "shutter" | "colour" | "special":
    [(channel, value)]}``
    in the order build_unified_step serializes them, plus the pixel-bar
    segment factors the colour part used. ``"level"`` is the dimmer block
    for a look on a fixture without a dimmer (_undimmed_level).

    ``segment_factors`` / ``movement_values`` override what the dimmer
    and movement blocks would give (the blended export path folds them
    across layers first, like the native renderer). ``looks``: the colour
    block is a look (_look_layers); it takes the place of the colours.
    ``grid`` is that of the dimmer blocks, ``heads`` that of the movement
    (utils/matrix_grid.lane_grid, head_grid)."""
    # Shutter: left out it is 0, and that is closed on many heads.
    parts = {"movement": [], "dimmer": [],
             "shutter": list(shutter_values_to_export(
                 fixture_def, fixture.current_mode).items()),
             "colour": [], "special": []}

    # Sample all effect types at this time
    if movement_values is _DERIVE:
        movement_values = sample_movement_wire(
            time_s, movement_blocks, global_fixture_idx,
            total_fixtures_for_effects, bpm, config=config,
            fixture=fixture, fixture_def=fixture_def,
            channels_dict=channels_dict, grid=heads)

    # Find the active dimmer block to check for twinkle effect
    active_dimmer_block = _active_block(dimmer_blocks, time_s)

    # No colour block: no colour channels, so a dimmer alone leaves an
    # RGB fixture dark, like native playback (decision 2026-10-13;
    # the export used to light it full white).

    # Pan/Tilt: coarse bytes, then the fine bytes where the wire
    # gives them (the mode has the fine channel, see movement_wire).
    if movement_values:
        pan, pan_fine, tilt, tilt_fine = movement_values
        for preset, value in (("PositionPan", pan),
                              ("PositionTilt", tilt),
                              ("PositionPanFine", pan_fine),
                              ("PositionTiltFine", tilt_fine)):
            if value is None:
                continue
            for ch in channels_dict.get(preset, ()):
                parts["movement"].append((ch['channel'], value))

    # Segmented fixtures (pixel bars, sunstrips): every dimmer effect
    # runs per segment, classified exactly like the native renderer
    # (utils/artnet/dmx_manager._apply_dimmer_block / _apply_dimmer_result).
    derived_factors, master_override, dimmer_per_channel = (
        _segmented_dimmer_plan(
            fixture, channels_dict, active_dimmer_block, time_s,
            global_fixture_idx, total_fixtures_for_effects, bpm,
            max_intensity, grid))
    if segment_factors is _DERIVE:
        segment_factors = derived_factors

    # Dimmer: every dimmer channel, in native order (dimmer_channels).
    dimmers = dimmer_channels(channels_dict)
    dimmer_value = None
    if dimmer_per_channel is None and master_override is None:
        # Also without a dimmer channel: a look needs the level then.
        # Use global_fixture_idx and total_fixtures_for_effects for
        # cross-group effects. No block: off.
        dimmer_value = sample_dimmer_at_time(
            time_s, dimmer_blocks, global_fixture_idx,
            total_fixtures_for_effects, step_idx, total_steps, bpm,
            max_intensity=max_intensity, fixture_name=fixture.name,
            grid=grid) or 0
    for seg_idx, ch in enumerate(dimmers):
        if dimmer_per_channel is not None:
            dimmer_to_use = (dimmer_per_channel[seg_idx]
                             if seg_idx < len(dimmer_per_channel) else 0)
        elif master_override is not None:
            # Colour-segmented bar: the master holds the block
            # level, the effect modulates the colour channels.
            dimmer_to_use = master_override
        else:
            dimmer_to_use = dimmer_value
        parts["dimmer"].append((ch['channel'], dimmer_to_use))

    if active_dimmer_block is not None:
        parts["level"] = _undimmed_level(
            dimmer_value, master_override, dimmer_per_channel,
            derived_factors)

    # Color channels
    colour_block = _active_block(colour_blocks, time_s)
    if looks is not None:
        plan, shown = looks
        number = global_fixture_idx
        colour = plan.fixture_colours(
            shown[0][0], number, parts.get("level")
            if number in plan.undimmed else segment_factors)
        parts["colour"] = [(ch, round_half_up(v)) for ch, v in colour.items()]
        parts["dimmer"] = _dim_by_look(parts["dimmer"], looks, number, colour)
    elif colour_block is not None:
        # Per emitter: (channel, value at full, number of its segment).
        emitters, wheel = kept(
            "colour", (colour_block, channels_dict, fixture_def), (),
            lambda: _colour_channels(colour_block, channels_dict,
                                     fixture_def))
        # Colour-segmented bars: each segment's colour is scaled by its
        # intensity from the shared effect (see the plan above).
        factors = segment_factors or ()
        count = len(factors)
        parts["colour"] = [
            (ch, int(value * factors[segment]) if segment < count
             else int(value)) for ch, value, segment in emitters]
        parts["colour"] += wheel

    special_block = _active_block(special_blocks, time_s)
    if special_block is not None:
        parts["special"] = kept(
            "special", (special_block, channels_dict), (),
            lambda: _special_channels(special_block, channels_dict))

    return parts, segment_factors


_PART_ORDER = ("movement", "dimmer", "shutter", "colour", "special")


def _new_step(step_idx: int, hold_ms: int) -> ET.Element:
    step = ET.Element("Step")
    step.set("Number", str(step_idx))
    step.set("FadeIn", "0")
    step.set("Hold", str(hold_ms))
    step.set("FadeOut", "0")
    return step


def _finish_step(step: ET.Element, values: List[Tuple[int, List]]
                 ) -> ET.Element:
    """``values``: (fixture id, [(channel, value)]) of each fixture."""
    # Drop zero-valued channels to match QLC+'s native saver convention
    # (engine/src/chaserstep.cpp:293). Absent channels render as 0 in the
    # scene, so playback is byte-identical and the file is ~30% smaller
    # (utils/to_xml/step_compaction.py has the details).
    chunks, count = [], 0
    for fixture_id, pairs in values:
        texts = [f"{ch},{value}" for ch, value in pairs if str(value) != "0"]
        if texts:
            chunks.append(f"{fixture_id}:{','.join(texts)}")
            count += len(texts)
    step.set("Values", str(count))
    step.text = ":".join(chunks)
    return step


def build_unified_step(
    step_idx: int,
    time_s: float,
    step_duration_ms: int,
    fixtures: List,
    fixture_id_map: Dict,
    fixture_definitions: Dict,
    dimmer_blocks: List,
    colour_blocks: List,
    movement_blocks: List,
    special_blocks: List,
    total_steps: int,
    all_lane_fixtures: List = None,  # Full fixture list for cross-group effects
    bpm: float = 120.0,  # BPM for timing calculations
    signature: str = "4/4",  # Time signature for movement calculations
    config: Any = None,  # Configuration object for spot targeting
    export_overrides: dict = None
) -> ET.Element:
    """
    Build a single unified step with all channel values for all fixtures.

    Each sublane picks the FIRST block in its list whose interval
    contains ``time_s``. The envelope path (one block active per
    sublane at a time) and the blended path's single-layer steps call
    this; build_blended_step handles several weighted layers.

    Args:
        step_idx: Step index
        time_s: Time in seconds for this step
        step_duration_ms: Step duration in milliseconds (the Hold)
        fixtures: List of fixture objects for THIS track
        fixture_id_map: Dict mapping (universe, address) to fixture IDs
        fixture_definitions: Dict of fixture definitions
        dimmer_blocks: List of DimmerBlock objects
        colour_blocks: List of ColourBlock objects
        movement_blocks: List of MovementBlock objects
        special_blocks: List of SpecialBlock objects
        total_steps: Total number of steps in the sequence
        all_lane_fixtures: Full fixture list for cross-group effects (ping-pong, waterfall)
        bpm: BPM for timing calculations
        signature: Time signature for movement calculations
        config: Configuration object for spot targeting

    Returns:
        ET.Element for the Step
    """
    # Use all_lane_fixtures for effect calculations (cross-group effects)
    if all_lane_fixtures is None:
        all_lane_fixtures = fixtures

    total_fixtures_for_effects = len(all_lane_fixtures)
    grid = lane_grid(config, all_lane_fixtures, dimmer_blocks)
    heads = head_grid(config, all_lane_fixtures, movement_blocks)
    looks = _look_layers(
        config, all_lane_fixtures, fixture_definitions,
        [(b, 1.0) for b in colour_blocks
         if b.start_time <= time_s < b.end_time][:1], time_s, bpm)

    # Build a lookup to find global fixture index from fixture object
    fixture_to_global_idx = {id(f): idx for idx, f in enumerate(all_lane_fixtures)}
    _max_intensity = export_overrides.get('group_max_intensity', 255) if export_overrides else 255

    step = _new_step(step_idx, step_duration_ms)
    values = []

    for fixture_idx, fixture in enumerate(fixtures):
        fixture_id = fixture_id_map.get((fixture.universe, fixture.address))
        if fixture_id is None:
            continue

        # Get fixture definition
        fixture_key = f"{fixture.manufacturer}_{fixture.model}"
        fixture_def = fixture_definitions.get(fixture_key)
        if not fixture_def:
            continue

        channels_dict = _all_channels(fixture_def, fixture.current_mode)
        if not channels_dict:
            continue

        # Get global fixture index for cross-group effects (ping-pong, waterfall)
        global_fixture_idx = fixture_to_global_idx.get(id(fixture), fixture_idx)

        parts, _ = _fixture_parts(
            fixture, fixture_def, channels_dict, time_s,
            global_fixture_idx, total_fixtures_for_effects,
            dimmer_blocks, colour_blocks, movement_blocks, special_blocks,
            step_idx, total_steps, bpm, signature, config, _max_intensity,
            grid=grid, looks=looks, heads=heads)
        values.append((fixture_id, [pair for part in _PART_ORDER
                                    for pair in parts[part]]))

    return _finish_step(step, values)


def _exact_timing(start_time: float, time_ms: float, length_ms: int,
                  count: int) -> List[Tuple[float, int]]:
    """``count`` equal steps over ``time_ms`` of effect time, as (time to
    sample at, whole milliseconds to hold). The holds add up to
    ``length_ms``; a step begins just inside its stretch, so float noise
    cannot put it on the wrong side of a strobe edge."""
    edges = [round(i * length_ms / count) for i in range(count + 1)]
    return [(start_time + i * time_ms / count / 1000.0 + 1e-6,
             edges[i + 1] - edges[i]) for i in range(count)]


def _cut_at_block_edges(timing: List[Tuple[float, int]], start_time: float,
                        blocks: List) -> List[Tuple[float, int]]:
    """Let a step begin where a block begins or ends. Steps are only as
    short as the effects need, so a second colour under a static dimmer
    would come late or not at all. An edge that would leave a step under
    the minimum moves the nearest step instead, or, between short steps,
    waits for the next one."""
    samples = [sample for sample, _hold in timing]
    begins = [0]
    for _sample, hold in timing:
        begins.append(begins[-1] + hold)          # the last one is the end
    for edge in sorted({t for b in blocks for t in (b.start_time, b.end_time)}):
        at = _event_ms(edge - start_time)
        if not 0 < at < begins[-1]:
            continue
        i = bisect.bisect_right(begins, at) - 1
        before, after = at - begins[i], begins[i + 1] - at
        if before == 0:
            samples[i] = max(samples[i], edge)
        elif min(before, after) >= MIN_STEP_DURATION_MS:
            begins.insert(i + 1, at)
            samples.insert(i + 1, edge)
        elif before < MIN_STEP_DURATION_MS <= after and i > 0:
            begins[i], samples[i] = at, edge
        elif after < MIN_STEP_DURATION_MS <= before and i + 1 < len(samples):
            begins[i + 1], samples[i + 1] = at, edge
    return [(sample, begins[i + 1] - begins[i])
            for i, sample in enumerate(samples)]


@_planes_once
def generate_unified_sequence_steps(
    fixtures: List,
    fixture_id_map: Dict,
    fixture_definitions: Dict,
    light_block,  # LightBlock object
    bpm: float,
    signature: str = "4/4",
    all_lane_fixtures: List = None,  # All fixtures in the lane for cross-group effects
    config: Any = None,  # Configuration object for spot targeting
    export_overrides: dict = None,
    tempo_at=None,
) -> Tuple[List[ET.Element], bool]:
    """
    Generate unified sequence steps for a light block.

    Combines all effect types (dimmer, colour, movement, special) into
    a single sequence with synchronized timing.

    Args:
        fixtures: List of fixture objects for THIS track (one fixture group)
        fixture_id_map: Dict mapping (universe, address) to fixture IDs
        fixture_definitions: Dict of fixture definitions
        light_block: LightBlock object containing all effect blocks
        bpm: Beats per minute
        signature: Time signature
        all_lane_fixtures: All fixtures in the lane (for cross-group effects like ping-pong)
                          If None, uses fixtures (single-group behavior)
        config: Configuration object for spot targeting
        tempo_at: Optional ``tempo_at(time_s) -> (bpm, signature)``, the
            song tempo at a time. Each step then samples with the tempo
            at its own time, as native playback reads it every frame,
            so an envelope playing past a tempo change keeps parity
            (the lane path does the same, generate_lane_segment_steps).
            The step grid keeps ``bpm`` and ``signature``, the tempo at
            the envelope start. Without it they apply to every step.

    Returns:
        (steps, loops): List of Step ET.Elements, and whether they are one
        period of the block that has to be looped for its length
    """
    # For cross-group effects, use the full lane fixture list
    if all_lane_fixtures is None:
        all_lane_fixtures = fixtures
    dimmer_blocks = light_block.dimmer_blocks if hasattr(light_block, 'dimmer_blocks') else []
    colour_blocks = light_block.colour_blocks if hasattr(light_block, 'colour_blocks') else []
    movement_blocks = light_block.movement_blocks if hasattr(light_block, 'movement_blocks') else []
    special_blocks = light_block.special_blocks if hasattr(light_block, 'special_blocks') else []

    # Debug: Log block counts
    logger.debug(f"        [unified_sequence] dimmer={len(dimmer_blocks)}, colour={len(colour_blocks)}, movement={len(movement_blocks)}, special={len(special_blocks)}")

    has_look = any(getattr(b, "look", "") for b in colour_blocks)
    surface = lane_surface(config, all_lane_fixtures) if has_look else None

    # Calculate the unified step grid
    step_times_ms, step_duration_ms = calculate_unified_step_grid(
        dimmer_blocks, colour_blocks, movement_blocks, special_blocks, bpm,
        signature, surface
    )

    logger.debug(f"        [unified_sequence] step_times_ms count={len(step_times_ms)}, step_duration_ms={step_duration_ms}")

    if not step_times_ms:
        logger.debug(f"        [unified_sequence] Returning empty - no step times calculated")
        return [], False

    all_blocks = dimmer_blocks + colour_blocks + movement_blocks + special_blocks
    start_time, total_ms = _time_range(all_blocks)

    # (time to sample at, length in ms) of every step
    # (a start between two milliseconds is rounded down: still dark)
    timing = [(max(t / 1000.0, start_time), step_duration_ms)
              for t in step_times_ms]
    count = _step_count(dimmer_blocks, movement_blocks, bpm, total_ms,
                        max(b.end_time for b in all_blocks) - start_time,
                        colour_blocks, surface)
    loop = None
    # A loop repeats at one tempo, so not across a tempo change.
    if (count > LOOP_ABOVE_STEPS or has_look) and not (tempo_at and any(
            tempo_at(at)[0] != bpm for at, _hold in timing)):
        loop = find_loop([dimmer_blocks, colour_blocks, movement_blocks,
                          special_blocks], bpm, all_lane_fixtures, total_ms,
                         lane_grid(config, all_lane_fixtures, dimmer_blocks),
                         surface)
    if loop is not None:
        in_loop = math.ceil(count * loop.period_ms / total_ms - 1e-6)
        if has_look:
            # Whole steps in a beat, also when the block ends inside one:
            # counted over the loop, with what the others need of it.
            others = _step_count(dimmer_blocks, movement_blocks, bpm,
                                 total_ms, total_ms / 1000)
            in_loop = max(
                math.ceil(others * loop.period_ms / total_ms - 1e-6),
                _step_count([], [], bpm, loop.length_ms,
                            loop.period_ms / 1000, colour_blocks, surface))
        timing = _exact_timing(start_time, loop.period_ms, loop.length_ms,
                               in_loop)
    elif has_look or any(b.effect_type == "strobe" for b in dimmer_blocks):
        # One step per phase leaves no room for rounding: steps of a
        # whole number of milliseconds slip against the strobe, and
        # against the beat a look changes on.
        # The exact length for a look: a millisecond short, its step on the
        # beat would sample the moment before.
        timing = _exact_timing(
            start_time, (max(b.end_time for b in all_blocks) - start_time)
            * 1000 if has_look else total_ms, total_ms, count)
    if loop is None:
        timing = _cut_at_block_edges(timing, start_time, all_blocks)

    total_steps = len(timing)
    steps = []

    for step_idx, (time_s, step_duration_ms) in enumerate(timing):
        step_bpm, step_signature = (tempo_at(time_s) if tempo_at
                                    else (bpm, signature))

        step = build_unified_step(
            step_idx=step_idx,
            time_s=time_s,
            step_duration_ms=step_duration_ms,
            fixtures=fixtures,
            fixture_id_map=fixture_id_map,
            fixture_definitions=fixture_definitions,
            dimmer_blocks=dimmer_blocks,
            colour_blocks=colour_blocks,
            movement_blocks=movement_blocks,
            special_blocks=special_blocks,
            total_steps=total_steps,
            all_lane_fixtures=all_lane_fixtures,  # Pass full fixture list for cross-group effects
            bpm=step_bpm,  # BPM for timing-based effects like ping-pong
            signature=step_signature,  # signature for movement timing
            config=config,  # Pass config for spot targeting
            export_overrides=export_overrides
        )

        steps.append(step)

    # Merge consecutive steps with identical values to reduce file size
    merged_steps = merge_identical_steps(steps)

    if loop is not None and len(merged_steps) == 1:
        # Nothing these fixtures show changes: one step for all of it.
        merged_steps[0].set("Hold", str(total_ms))
        loop = None

    return merged_steps, loop is not None


def merge_identical_steps(steps: List[ET.Element]) -> List[ET.Element]:
    """
    Merge consecutive steps that have identical channel values.

    This optimization reduces file size and improves QLC+ performance by
    combining steps where nothing changes into single steps with longer hold times.

    Args:
        steps: List of Step ET.Elements

    Returns:
        List of merged Step ET.Elements with renumbered step indices
    """
    if not steps or len(steps) <= 1:
        return steps

    merged = []
    current_step = steps[0]
    current_values = current_step.text
    current_hold = int(current_step.get("Hold", 0))

    for next_step in steps[1:]:
        next_values = next_step.text
        next_hold = int(next_step.get("Hold", 0))

        if next_values == current_values:
            # Same values - merge by adding hold times. A fade step
            # (step_fades) lasts FadeIn + Hold; fading to the values
            # already reached is a hold, so its whole duration adds.
            current_hold += int(next_step.get("FadeIn", 0)) + next_hold
        else:
            # Different values - save current step and start new one
            merged_step = ET.Element("Step")
            merged_step.set("Number", str(len(merged)))
            merged_step.set("FadeIn", current_step.get("FadeIn", "0"))
            merged_step.set("Hold", str(current_hold))
            merged_step.set("FadeOut", current_step.get("FadeOut", "0"))
            merged_step.set("Values", current_step.get("Values", "0"))
            merged_step.text = current_values
            merged.append(merged_step)

            # Start tracking the new step
            current_step = next_step
            current_values = next_values
            current_hold = next_hold

    # Don't forget the last step
    merged_step = ET.Element("Step")
    merged_step.set("Number", str(len(merged)))
    merged_step.set("FadeIn", current_step.get("FadeIn", "0"))
    merged_step.set("Hold", str(current_hold))
    merged_step.set("FadeOut", current_step.get("FadeOut", "0"))
    merged_step.set("Values", current_step.get("Values", "0"))
    merged_step.text = current_values
    merged.append(merged_step)

    return merged


# -- lane-level sampling (docs/timeline-ramps-plan.md stage 3, D6, D11) --
#
# A lane whose envelopes neither overlap nor carry ramps or sublane
# overlaps exports exactly as above: one Sequence per envelope, the
# uniform grid, first match per sublane (at most one block is active,
# so first match IS the timeline sampler's answer). Everything else
# goes through the shared sampler (utils/timeline_sampling), the same
# resolve native playback uses: a cluster of time-overlapping envelopes
# becomes ONE Sequence sampling the lane fold, on a grid that adds the
# block edges and a sub-grid inside every ramp, and step_fades
# collapses the linear stretches back into FadeIn steps.

#: Ramp sub-grid: at most this many samples per ramp, never closer
#: than RAMP_SAMPLE_MIN_MS (QLC+ runs at 50 Hz; shorter steps stretch).
RAMP_SAMPLES_MAX = 64
RAMP_SAMPLE_MIN_MS = 40
#: Step cap per lane-sampled Sequence (warned when hit; the envelope
#: path keeps its silent 512 clamp, which nothing there reaches).
SEGMENT_STEP_CAP = 2048

_EPS = 1e-9


def envelope_bounds(envelope) -> Optional[Tuple[float, float]]:
    """(start, end) of an envelope from its sublane blocks, the range
    the export has always used; None for an empty envelope."""
    subs = [sub for attr in SUBLANE_ATTRS
            for sub in getattr(envelope, attr, None) or ()]
    if not subs:
        return None
    return (min(b.start_time for b in subs), max(b.end_time for b in subs))


def needs_lane_sampling(envelope) -> bool:
    """True when an envelope cannot take the envelope path on its own:
    a block with a ramp, or two blocks of one sublane overlapping."""
    for attr in SUBLANE_ATTRS:
        blocks = list(getattr(envelope, attr, None) or ())
        if any(block_ramps(b) != (0.0, 0.0) for b in blocks):
            return True
        if len(blocks) > 1 and find_overlaps(blocks):
            return True
    return False


def lane_segments(envelopes) -> List[List]:
    """The lane's envelopes with content, grouped into clusters of
    time-overlapping envelopes (a positive-length overlap; touching
    envelopes stay apart). Clusters come in the order of their first
    member in the lane list, members in list order, so a lane without
    overlapping envelopes yields ``[[e0], [e1], ...]`` in list order,
    exactly the envelope path's order."""
    bounded = [(i, env, bounds) for i, env in enumerate(envelopes)
               for bounds in [envelope_bounds(env)] if bounds is not None]
    order = sorted(bounded, key=lambda item: (item[2][0], item[0]))
    clusters: List[List] = []
    current: List = []
    current_end = 0.0
    for item in order:
        start, end = item[2]
        if current and min(end, current_end) - start > _EPS:
            current.append(item)
            current_end = max(current_end, end)
        else:
            if current:
                clusters.append(current)
            current = [item]
            current_end = end
    if current:
        clusters.append(current)
    clusters.sort(key=lambda cluster: min(item[0] for item in cluster))
    return [[item[1] for item in sorted(cluster, key=lambda item: item[0])]
            for cluster in clusters]


class LaneSampler:
    """One lane's sublane blocks (every envelope, lane iteration order)
    with a prebuilt LaneSublanePlan per sublane type."""

    def __init__(self, envelopes):
        self.blocks = {attr: [sub for env in envelopes
                              for sub in getattr(env, attr, None) or ()]
                       for attr in SUBLANE_ATTRS}
        self.plans = {attr: LaneSublanePlan(blocks)
                      for attr, blocks in self.blocks.items() if blocks}

    def layers(self, attr: str, time_s: float):
        """[(block, weight)] the renderer applies (active_layers)."""
        plan = self.plans.get(attr)
        if plan is None:
            return []
        return active_layers(self.blocks[attr], time_s, plan)

    def ramp_regions(self) -> List[Tuple[float, float]]:
        """Every effective ramp (crossfades included) as (start, end) in
        seconds: the stretches where a weight moves linearly."""
        regions = []
        for plan in self.plans.values():
            for entry in plan.entries:
                block = entry.block
                r_in, r_out = clamp_ramps(entry.ramp_in, entry.ramp_out,
                                          block.end_time - block.start_time)
                if r_in > 0:
                    regions.append((block.start_time, block.start_time + r_in))
                if r_out > 0:
                    regions.append((block.end_time - r_out, block.end_time))
        return regions


def _event_ms(seconds: float) -> int:
    """First whole millisecond at or after an event, so a sample there
    already sees it (a block start is active, an end is over)."""
    return int(math.ceil(seconds * 1000.0 - 1e-6))


def segment_step_times(sampler: LaneSampler, envelopes, bpm: float,
                       signature: str = "4/4", on_cap=None,
                       tempo_at=None, surface=None):
    """The step grid for one lane-sampled segment (``envelopes`` is the
    cluster). Returns ``(times_ms, cut_points_ms, regions_ms, start_ms,
    end_ms)``.

    MANDATORY points: the segment start, every block start and end
    inside it, every ramp region edge. OPTIONAL points: each member
    envelope's own uniform grid (calculate_unified_step_grid, so effect
    resolution is what the envelope path gives) and a sub-grid inside
    every ramp, ``n = clamp(length // 40 ms, 1, 64)`` intervals. An
    optional point closer than 40 ms to a kept point is dropped. Over
    SEGMENT_STEP_CAP points the optional ones thin out evenly first and
    ``on_cap`` is called. ``tempo_at(time_s) -> (bpm, signature)``,
    when given, sets each envelope's grid tempo at that envelope's own
    start (what the envelope path uses); otherwise ``bpm`` and
    ``signature`` apply to every member. ``surface``: the grid the looks
    run over (lane_surface), if any."""
    bounds = [envelope_bounds(env) for env in envelopes]
    seg_start = min(b[0] for b in bounds)
    seg_end = max(b[1] for b in bounds)
    start_ms = int(seg_start * 1000)
    end_ms = int(seg_end * 1000)

    mandatory = {start_ms}
    for blocks in sampler.blocks.values():
        for block in blocks:
            if block.end_time <= seg_start or block.start_time >= seg_end:
                continue
            for edge in (block.start_time, block.end_time):
                ms = _event_ms(edge)
                if start_ms < ms < end_ms:
                    mandatory.add(ms)

    optional = set()
    regions_ms = []
    for lo, hi in sampler.ramp_regions():
        if hi <= seg_start + _EPS or lo >= seg_end - _EPS:
            continue
        lo_ms, hi_ms = _event_ms(lo), _event_ms(hi)
        regions_ms.append((lo_ms, hi_ms))
        for edge in (lo_ms, hi_ms):
            if start_ms < edge < end_ms:
                mandatory.add(edge)
        intervals = max(1, min(RAMP_SAMPLES_MAX,
                               (hi_ms - lo_ms) // RAMP_SAMPLE_MIN_MS))
        for k in range(1, intervals):
            ms = _event_ms(lo + (hi - lo) * k / intervals)
            if start_ms <= ms < end_ms:
                optional.add(ms)

    for env, (env_start, _env_end) in zip(envelopes, bounds):
        env_bpm, env_signature = (tempo_at(env_start) if tempo_at
                                  else (bpm, signature))
        times, _ = calculate_unified_step_grid(
            list(env.dimmer_blocks), list(env.colour_blocks),
            list(env.movement_blocks), list(env.special_blocks),
            env_bpm, env_signature, surface)
        has_look = any(getattr(b, "look", "") for b in env.colour_blocks)
        if has_look or any(
                b.effect_type == "strobe" for b in env.dimmer_blocks):
            # One step per phase: whole-millisecond steps would slip
            # against the strobe or the look (see
            # generate_unified_sequence_steps).
            length_ms = (_env_end - env_start) * 1000.0
            count = len(times)
            if has_look:        # whole steps in a beat
                count = _step_count(
                    env.dimmer_blocks, env.movement_blocks, env_bpm,
                    int(length_ms), length_ms / 1000.0, env.colour_blocks,
                    surface)
            times = [_event_ms(env_start + i * length_ms / count / 1000.0)
                     for i in range(count)]
        optional.update(t for t in times if start_ms <= t < end_ms)

    kept = sorted(mandatory)
    accepted: List[int] = []
    for ms in sorted(optional - mandatory):
        k = bisect.bisect_left(kept, ms)
        if k > 0 and ms - kept[k - 1] < RAMP_SAMPLE_MIN_MS:
            continue
        if k < len(kept) and kept[k] - ms < RAMP_SAMPLE_MIN_MS:
            continue
        if accepted and ms - accepted[-1] < RAMP_SAMPLE_MIN_MS:
            continue
        accepted.append(ms)

    if len(kept) + len(accepted) > SEGMENT_STEP_CAP:
        if on_cap is not None:
            on_cap()
        if len(kept) >= SEGMENT_STEP_CAP:
            stride = math.ceil(len(kept) / SEGMENT_STEP_CAP)
            times = kept[::stride]
        else:
            room = SEGMENT_STEP_CAP - len(kept)
            stride = math.ceil(len(accepted) / room)
            times = sorted(set(kept) | set(accepted[::stride]))
    else:
        times = sorted(set(kept) | set(accepted))
    cut_points = sorted(mandatory | {end_ms})
    return times, cut_points, sorted(regions_ms), start_ms, end_ms


def _blend_class_table(channels_dict) -> Dict[int, str]:
    """Export channel number -> blend class for one fixture, the export
    side of DMXManager._blend_classes: later kinds win where a channel
    is listed twice (RGB channels of group "Colour" are also listed as
    the wheel; they blend as emitters), the dimmer wins over all."""
    kinds = (
        (("ColorMacro", "ColorWheel", "Colour"), "colour_wheel"),
        (("GoboWheel", "Gobo", "GoboIndex"), "gobo"),
        (("GoboWheelRotation", "GoboRotation"), "gobo_rotation"),
        (("Prism",), "prism"),
        (("PrismRotation",), "prism_rotation"),
        (("BeamFocusNearFar", "BeamFocusFarNear"), "focus"),
        (("BeamZoomSmallBig", "BeamZoomBigSmall"), "zoom"),
        (("PositionPan", "PositionPanFine"), "pan"),
        (("PositionTilt", "PositionTiltFine"), "tilt"),
        (("IntensityCyan",), "cyan"),
        (("IntensityMagenta",), "magenta"),
        (("IntensityYellow",), "yellow"),
        (("IntensityRed",), "red"),
        (("IntensityGreen",), "green"),
        (("IntensityBlue",), "blue"),
        (("IntensityWhite",), "white"),
        (("IntensityAmber",), "amber"),
        (("IntensityUV",), "uv"),
        (("IntensityLime",), "lime"),
        (DIMMER_CHANNEL_KEYS, "dimmer"),
    )
    table: Dict[int, str] = {}
    for presets, kind in kinds:
        cls = CHANNEL_CLASSES.get(kind, DEFAULT_CLASS)
        for preset in presets:
            for ch in channels_dict.get(preset, ()):
                table[ch['channel']] = cls
    return table


def _first_wins(pairs) -> Dict[int, Any]:
    out: Dict[int, Any] = {}
    for channel, value in pairs:
        out.setdefault(channel, value)
    return out


def build_blended_step(
    step_idx: int,
    time_s: float,
    hold_ms: int,
    fixtures: List,
    fixture_id_map: Dict,
    fixture_definitions: Dict,
    layers: Dict[str, List[Tuple[Any, float]]],
    total_steps: int,
    all_lane_fixtures: List = None,
    bpm: float = 120.0,
    signature: str = "4/4",
    config: Any = None,
    export_overrides: dict = None,
) -> ET.Element:
    """One step from the sampler's layers per sublane attribute
    (``{"dimmer_blocks": [(block, weight)], ...}``, bottom up), folded
    exactly like DMXManager's blended path (D2, D10): each layer's
    channel values come from the single-block code, then fold per
    channel class with one half-up rounding; pixel-bar segment factors
    fold before the colour layers use them; movement interpolates in
    solver space before the one yoke conversion. When every sublane
    has at most one layer at full weight this IS build_unified_step."""
    dimmer_layers = list(layers.get("dimmer_blocks", ()))
    colour_layers = list(layers.get("colour_blocks", ()))
    movement_layers = list(layers.get("movement_blocks", ()))
    special_layers = list(layers.get("special_blocks", ()))
    stacks = (dimmer_layers, colour_layers, movement_layers, special_layers)
    if all(len(stack) <= 1 and all(w >= 1.0 for _, w in stack)
           for stack in stacks):
        return build_unified_step(
            step_idx, time_s, hold_ms, fixtures, fixture_id_map,
            fixture_definitions, *[[b for b, _ in stack] for stack in stacks],
            total_steps, all_lane_fixtures=all_lane_fixtures, bpm=bpm,
            signature=signature, config=config,
            export_overrides=export_overrides)

    if all_lane_fixtures is None:
        all_lane_fixtures = fixtures
    total = len(all_lane_fixtures)
    grid = lane_grid(config, all_lane_fixtures,
                     [block for block, _ in dimmer_layers])
    heads = head_grid(config, all_lane_fixtures,
                      [block for block, _ in movement_layers])
    looks = _look_layers(config, all_lane_fixtures, fixture_definitions,
                         colour_layers, time_s, bpm)
    global_idx = {id(f): idx for idx, f in enumerate(all_lane_fixtures)}
    max_intensity = (export_overrides.get('group_max_intensity', 255)
                     if export_overrides else 255)

    step = _new_step(step_idx, hold_ms)
    values = []
    for fixture_idx, fixture in enumerate(fixtures):
        fixture_id = fixture_id_map.get((fixture.universe, fixture.address))
        if fixture_id is None:
            continue
        fixture_def = fixture_definitions.get(
            f"{fixture.manufacturer}_{fixture.model}")
        if not fixture_def:
            continue
        channels_dict = _all_channels(fixture_def, fixture.current_mode)
        if not channels_dict:
            continue
        gidx = global_idx.get(id(fixture), fixture_idx)
        classes = kept("classes", (channels_dict,), (),
                       lambda: _blend_class_table(channels_dict))

        def parts_for(dimmer=(), colour=(), movement=(), special=(), **kw):
            return _fixture_parts(
                fixture, fixture_def, channels_dict, time_s, gidx, total,
                list(dimmer), list(colour), list(movement), list(special),
                step_idx, total_steps, bpm, signature, config,
                max_intensity, grid=grid, **kw)

        # Dimmer layers, and the pixel-bar segment factors they leave.
        contributions, segment_layers, level_layers = [], [], []
        for block, weight in dimmer_layers:
            parts, segments = parts_for(dimmer=[block])
            level_layers.append((parts.get("level"), weight))
            contributions.append((_first_wins(parts["dimmer"]), weight))
            segment_layers.append((segments, weight))
        dimmer = fold_contributions(contributions, classes)
        folded_segments = None
        if segment_layers:
            has_dimmer = bool(dimmer_channels(channels_dict))
            segment_class = LERP if has_dimmer else SCALE
            folded = None
            for segments, weight in segment_layers:
                folded = blend_channels(
                    folded, dict(enumerate(segments)) if segments else {},
                    weight, default=segment_class)
            if folded:
                folded_segments = [folded.get(i, 0.0)
                                   for i in range(max(folded) + 1)]

        factors = folded_segments
        if looks is not None and gidx in looks[0].undimmed:
            factors = looks[0].fold_levels(gidx, level_layers)
        contributions = []
        for n, (block, weight) in enumerate(colour_layers):
            shown = looks[1][n][0] if looks is not None else None
            contributions.append((
                _first_wins(parts_for(
                    colour=[block], segment_factors=folded_segments)[0]
                    ["colour"]) if shown is None
                else looks[0].fixture_colours(shown, gidx, factors), weight))
        colour = fold_contributions(contributions, classes)
        if looks is not None:
            dimmer = dict(_dim_by_look(list(dimmer.items()), looks, gidx,
                                       colour))

        movement_pairs = []
        if movement_layers:
            pan = tilt = None
            references = []
            for block, weight in movement_layers:
                place = head_place(block, heads, gidx, total)
                own_pan, own_tilt = movement_solver_position(
                    time_s, block, *place, bpm, config=config,
                    fixture=fixture, ranges=movement_ranges(fixture_def),
                    fine=_wire_fine(channels_dict))
                references.append((movement_pan_reference(
                    time_s, block, *place, bpm, config=config,
                    fixture=fixture, fixture_def=fixture_def,
                    channels_dict=channels_dict), weight))
                if pan is None:
                    pan, tilt = own_pan, own_tilt
                else:
                    pan = pan * (1.0 - weight) + own_pan * weight
                    tilt = tilt * (1.0 - weight) + own_tilt * weight
            position = movement_wire(fixture, pan, tilt, fixture_def,
                                     channels_dict,
                                     pan_reference=blend_references(
                                         references))
            movement_pairs = parts_for(movement_values=position)[0]["movement"]

        special_pairs = []
        if special_layers:
            special_pairs = parts_for(
                special=[special_layers[-1][0]])[0]["special"]

        values.append((fixture_id, [
            *movement_pairs, *dimmer.items(),
            *shutter_values_to_export(fixture_def,
                                      fixture.current_mode).items(),
            *colour.items(), *special_pairs]))
    return _finish_step(step, values)


def _dark_start_ok(fixtures, fixture_definitions) -> bool:
    """True when every channel of the track's fixtures is an intensity
    (HTP) channel: a QLC+ Sequence starting on such a track fades from
    0, so a fade from dark may start on its first step (step_fades)."""
    for fixture in fixtures:
        fixture_def = fixture_definitions.get(
            f"{fixture.manufacturer}_{fixture.model}")
        if not fixture_def:
            continue
        if shutter_values_to_export(fixture_def, fixture.current_mode):
            return False    # it would sweep through the strobe speeds
        channels_dict = get_channels_by_property(
            fixture_def, fixture.current_mode, _ALL_PRESETS)
        for preset, channels in (channels_dict or {}).items():
            if channels and not preset.startswith("Intensity"):
                return False
    return True


def _fine_channel_keys(fixtures, fixture_id_map, fixture_definitions):
    """{(fixture id, channel)} of the track's fine pan/tilt channels:
    the collapse keeps them sampled (step_fades ``hold_keys``)."""
    keys = set()
    for fixture in fixtures:
        fixture_id = fixture_id_map.get((fixture.universe, fixture.address))
        fixture_def = fixture_definitions.get(
            f"{fixture.manufacturer}_{fixture.model}")
        if fixture_id is None or not fixture_def:
            continue
        channels_dict = get_channels_by_property(
            fixture_def, fixture.current_mode, _ALL_PRESETS)
        for preset in ("PositionPanFine", "PositionTiltFine"):
            for ch in (channels_dict or {}).get(preset, ()):
                keys.add((fixture_id, ch['channel']))
    return keys


@_planes_once
def generate_lane_segment_steps(
    fixtures: List,
    fixture_id_map: Dict,
    fixture_definitions: Dict,
    sampler: LaneSampler,
    envelopes: List,
    bpm: float,
    signature: str = "4/4",
    all_lane_fixtures: List = None,
    config: Any = None,
    export_overrides: dict = None,
    collapse: bool = True,
    on_cap=None,
    tempo_at=None,
) -> Tuple[List[ET.Element], int]:
    """Steps for one lane-sampled segment (a cluster of envelopes, see
    lane_segments) and its start in ms. Every step samples the WHOLE
    lane through ``sampler`` at its start time (clamped into the
    segment), holds until the next one, and with ``collapse`` the
    linear stretches become FadeIn steps (step_fades).

    ``tempo_at(time_s) -> (bpm, signature)`` gives the song tempo at a
    time: each step then samples with the tempo at its own time, as
    native playback does (DMXManager reads the BPM at the frame time),
    so a cluster spanning a tempo change keeps native parity. Without
    it ``bpm`` and ``signature`` apply to the whole segment."""
    times, cut_points, regions, start_ms, end_ms = segment_step_times(
        sampler, envelopes, bpm, signature, on_cap=on_cap,
        tempo_at=tempo_at,
        surface=lane_surface(config, all_lane_fixtures or fixtures)
        if any(getattr(b, "look", "")
               for b in sampler.blocks["colour_blocks"]) else None)
    seg_start = min(envelope_bounds(env)[0] for env in envelopes)
    steps = []
    total_steps = len(times)
    for idx, at_ms in enumerate(times):
        hold = (times[idx + 1] if idx + 1 < len(times) else end_ms) - at_ms
        time_s = max(at_ms / 1000.0, seg_start)
        layers = {attr: sampler.layers(attr, time_s)
                  for attr in SUBLANE_ATTRS}
        step_bpm, step_signature = (tempo_at(time_s) if tempo_at
                                    else (bpm, signature))
        steps.append(build_blended_step(
            idx, time_s, hold, fixtures, fixture_id_map,
            fixture_definitions, layers, total_steps,
            all_lane_fixtures=all_lane_fixtures, bpm=step_bpm,
            signature=step_signature, config=config,
            export_overrides=export_overrides))
    if collapse:
        steps = collapse_linear_runs(
            steps, times, cut_points, regions,
            allow_dark_start=_dark_start_ok(fixtures, fixture_definitions),
            hold_keys=_fine_channel_keys(fixtures, fixture_id_map,
                                         fixture_definitions))
    return merge_identical_steps(steps), start_ms
