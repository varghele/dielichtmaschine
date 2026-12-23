# utils/artnet/live_layer.py
"""The Live busk surface as an output-arbiter layer
(docs/output-sync-plan.md phase 3) - the first pass where the Live
tab makes actual light.

The layer renders ``LiveState`` (gui/tabs/live_tab.py) through
FixtureChannelMaps into (values, mask) frames, claiming ONLY what the
busk programmer actually drives:

- A group with an APPLIED COLOUR claims its fixtures' dimmer (at the
  group's pre-grandmaster level), colour channels (swatch RGB; the
  two-colour swatches alternate primary/secondary across the group's
  fixtures by stage X) and shutter-open. A claim to zero on the unused
  colour channels is deliberate: a red busk over a blue show must read
  red, not purple. Fixtures with NO RGB emitters but a colour wheel
  (wheel-only movers) get the wheel steered to the nearest slot via
  the same rgb_to_color_wheel mapping playback uses.
- The ACTIVE SCENE (LiveState.scene, resolved through the injected
  scene_provider) claims its listed groups exactly like an applied
  colour - selection-independent, same level/strobe treatment - but
  BELOW explicit swatches: a touched swatch on a group overrides the
  scene on that group. Second touch releases (the state contract).
- A group with a COLOUR FX (LiveState.colour_fx, per group, e.g.
  "rainbow") claims colour like a swatch but from a PROCEDURAL,
  time-cycling source (overriding the static swatch/scene on that
  group). The hue fans across the group's fixtures by stage X, so the
  group reads as a moving rainbow.
- A group with a LOOK (LiveState.looks, effects/looks.py) is a picture in
  motion over the group's grid, written pixel by pixel in the colours of
  its swatch (else its scene, else white) by utils/artnet/look_writer.py.
  A colour FX colours the look. It runs in the Live tempo, and PAUSE
  freezes it.
- A group HELD ON FLASH without a colour claims only dimmer +
  shutter - the show's colour keeps showing through underneath at
  busk intensity (dimmer merges HTP in the arbiter).
- STROBE ON chops the claimed dimmers against the wall clock at a
  rate mapped from the strobe fader - real time-based output, no
  capability guessing on shutter channels.
- Fixtures without a dimmer channel get their COLOUR scaled by the
  level instead (and flash-only reads as a white flash).
- A mover group with an APPLIED POSITION (LiveState.positions, per
  group) claims pan + tilt on its pan/tilt-capable fixtures, aimed at
  the palette's stage-space target through the same calculate_pan_tilt
  path the playback layer uses for spot-targeted MovementBlocks, at the
  definition's physical ranges (FixtureChannelMap.pan_range/tilt_range),
  encoded 16-bit (pan_tilt_to_dmx16): coarse + fine bytes, so the aim
  resolves to the fixture's real precision instead of the ~2-degree
  coarse step - and the claimed fines keep a movement block underneath
  from jittering the busked aim. Position claims NO dimmer and NO
  shutter: movers can be pre-aimed dark, and intensity stays whatever
  the show (or a busk colour/flash) says.
- Groups without busk content claim nothing - RELEASE ALL clears the
  programmer, the claims vanish, and every channel falls through to
  whatever runs underneath. That IS busk-on-top.
- A LiveEngine (utils/artnet/live_engine.py), when injected, renders
  the running riff/intensity/shape slots as the layer's BASE frame:
  the explicit writes above overlay it per claimed channel, so a
  touched swatch beats a running riff's colour on that group while
  the riff's other claims keep playing.

A fixture in several claimed groups is written once per group in
config-group order - later groups win, mirroring the playback layer's
lane-order-wins call (locked 2026-07-11).

Grandmaster and DBO are NOT applied here: LiveState feeds them to the
arbiter's post-merge master stage (gui.py wiring), so they cap
timeline/Auto playback too.
"""

from typing import Callable, Dict, Optional, Tuple

from config.models import primary_group
from effects.content import POOL_PREFIX
from effects.timing import parse_speed
from utils.matrix_grid import group_grid
from utils.orientation import calculate_pan_tilt, pan_tilt_to_dmx16
from utils.position_presets import (
    compute_presets, group_has_movers, resolve_position_target,
)

from .arbiter import Frame
from .dmx_manager import channel_map_of, rgb_to_color_wheel
from .look_writer import LookPlan

# Strobe rate fader (0-100) maps linearly onto this chop frequency
# band (Hz); 50% duty cycle against the arbiter clock.
STROBE_MIN_HZ = 1.0
STROBE_MAX_HZ = 10.0

# COLOUR FX "rainbow": seconds for one full hue rotation, and the hue
# spread across a group's fixtures (by stage-X order) so the group reads
# as a moving rainbow rather than one flat colour cycling in unison.
RAINBOW_PERIOD_S = 6.0
RAINBOW_SPREAD = 1.0


def _rainbow_rgb(now: float, index: int, total: int) -> Tuple[int, int, int]:
    """Full-saturation rainbow colour at wall time ``now`` for fixture
    ``index`` of ``total`` in the group: the hue advances one full turn
    per RAINBOW_PERIOD_S and fans RAINBOW_SPREAD across the group."""
    import colorsys
    fan = (index / total) * RAINBOW_SPREAD if total else 0.0
    hue = ((now / RAINBOW_PERIOD_S) + fan) % 1.0
    red, green, blue = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
    return (round(red * 255), round(green * 255), round(blue * 255))


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    value = (hex_color or "").lstrip("#")
    if len(value) != 6:
        return (0, 0, 0)
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


def level_local(submasters, flash, blackout, group: str) -> float:
    """The PRE-GRANDMASTER 0..1 busk level of ``group``: unknown groups
    0, a held flash forces full, the soft blackout zeroes, else the
    submaster. The one copy of the rule - LiveState.group_level_local
    delegates here. A single ``get`` (never "in" then "[...]") so a
    submaster table rebuilt mid-call cannot raise KeyError."""
    level = submasters.get(group)
    if level is None:
        return 0.0
    if group in flash:
        return 1.0
    if blackout:
        return 0.0
    return level / 100.0


class BuskStateSnapshot:
    """One frame's copy of the LiveState fields the busk layer reads.

    render() runs on the arbiter thread while the Live tab mutates the
    state on the UI thread (a swatch released, RELEASE ALL, a config
    sync rebuilding the tables). Reading the live object meant a key
    could vanish between an "in" check and the lookup after it - a
    KeyError that cost the busk layer its whole frame. Each container
    is copied once here (``dict()``/``frozenset()`` of str-keyed
    containers is one atomic C-level copy under the GIL) and the frame
    renders from the copies.
    """

    __slots__ = ("scene", "colours", "colour_fx", "looks", "paused_looks",
                 "bpm", "flash", "positions", "submasters", "blackout",
                 "strobe_on", "strobe_rate")

    def __init__(self, state) -> None:
        self.scene = getattr(state, "scene", None)
        self.colours = dict(getattr(state, "colours", None) or {})
        self.colour_fx = dict(getattr(state, "colour_fx", None) or {})
        self.looks = dict(getattr(state, "looks", None) or {})
        self.paused_looks = frozenset(
            r["key"] for r in list(getattr(state, "running", None) or ())
            if r["kind"] == "look" and r["paused"])
        self.bpm = getattr(state, "bpm", 120.0)
        self.flash = frozenset(getattr(state, "flash", None) or ())
        self.positions = dict(getattr(state, "positions", None) or {})
        self.submasters = dict(getattr(state, "submasters", None) or {})
        self.blackout = bool(getattr(state, "blackout", False))
        self.strobe_on = bool(getattr(state, "strobe_on", False))
        self.strobe_rate = getattr(state, "strobe_rate", 50)

    def group_level_local(self, group: str) -> float:
        return level_local(self.submasters, self.flash, self.blackout,
                           group)


def aim_point_dmx16(config, fixture, target, pan_range: float,
                    tilt_range: float) -> Tuple[int, int, int, int]:
    """One mover's 16-bit SOLVER-convention aim at a stage-space point:
    (pan_coarse, pan_fine, tilt_coarse, tilt_fine), the bytes the
    position claims write before the arbiter's hardware pass. The
    .qxw export's static aims (preset scenes, the Virtual Console)
    call it too, so they aim exactly like the Live POSITION pool
    (docs/yoke-export-parity-plan.md, Stage 2)."""
    # Orientation comes from the PRIMARY group (groups[0] drives
    # orientation - locked first-group-wins), same as the playback
    # layer's spot targeting.
    primary = primary_group(config, fixture) if config is not None \
        else None
    mounting, yaw, pitch, roll = fixture.get_effective_orientation(primary)
    fixture_z = fixture.get_effective_z(primary)
    pan_deg, tilt_deg = calculate_pan_tilt(
        fixture_x=fixture.x, fixture_y=fixture.y, fixture_z=fixture_z,
        target_x=target[0], target_y=target[1], target_z=target[2],
        mounting=mounting, yaw=yaw, pitch=pitch, roll=roll,
        pan_range=pan_range, tilt_range=tilt_range,
    )
    # 16-bit aim: the coarse byte alone quantizes a 540-degree pan to
    # ~2 degrees (~18 cm at 5 m); writing the fine bytes takes the aim
    # to the fixture's real resolution.
    return pan_tilt_to_dmx16(pan_deg, tilt_deg, pan_range, tilt_range)


def aim_fixture_at_position(write, config, presets_by_id, position_id,
                            fixture, fixture_map) -> None:
    """Aim one mover at a POSITION-pool id, writing through ``write``
    (``write(fixture_map, offsets, value)``). Shared by the busk
    layer's position palettes and the pause-look layer's scene aims so
    both aim EXACTLY alike (2026-07-17)."""
    if not (fixture_map.pan_channels or fixture_map.tilt_channels):
        return
    target = resolve_position_target(config, presets_by_id, position_id,
                                     fixture)
    if target is None:
        return
    pan_c, pan_f, tilt_c, tilt_f = aim_point_dmx16(
        config, fixture, target, fixture_map.pan_range,
        fixture_map.tilt_range)
    # Claiming the fines also keeps a movement block underneath from
    # jittering the busked aim.
    write(fixture_map, fixture_map.pan_channels, pan_c)
    write(fixture_map, fixture_map.tilt_channels, tilt_c)
    write(fixture_map, fixture_map.pan_fine_channels, pan_f)
    write(fixture_map, fixture_map.tilt_fine_channels, tilt_f)


class LiveBuskLayer:
    """Arbiter LIVE layer over a ``LiveState``.

    ``config_provider`` is a zero-arg callable returning the current
    Configuration (the main window rebinds its config object on load,
    so the layer must not hold a stale reference). ``swatches`` is the
    Live tab's COLOUR_SWATCHES table, injected so this module stays
    gui-free: an iterable of (id, label, primary_hex, secondary_hex).

    Channel maps arrive via :meth:`set_fixture_maps` - the arbiter
    forwards whatever the active playback controller registered, so
    the busk layer lights up as soon as ArtNet output is enabled
    anywhere.
    """

    def __init__(self, state, config_provider: Callable,
                 swatches=(), scene_provider: Optional[Callable] = None,
                 engine=None,
                 shape_groups_provider: Optional[Callable] = None,
                 dimmer_groups_provider: Optional[Callable] = None
                 ) -> None:
        self._state = state
        self._config_provider = config_provider
        self._swatch_colors: Dict[str, Tuple[str, Optional[str]]] = {
            swatch_id: (primary, secondary)
            for swatch_id, _label, primary, secondary in swatches
        }
        # Zero-arg-plus-key resolver for the SCENES pool: maps a
        # "category/name" LiveState.scene key to the Scene object (or
        # None). Injected (the tab owns the SceneLibrary) so this
        # module stays gui-free.
        self._scene_provider = scene_provider
        # Optional LiveEngine (utils/artnet/live_engine.py): its merged
        # slot frame renders BELOW the explicit busk writes - a touched
        # swatch beats a running riff's colour on that group.
        self._engine = engine
        # Zero-arg callable naming the groups a MOVEMENT SHAPE currently
        # covers (the movement binder's active_groups). Their held
        # positions become the shape's ANCHOR instead of a busk aim -
        # writing the static aim on top would freeze the orbit.
        self._shape_groups_provider = shape_groups_provider
        # Zero-arg callable naming the groups whose ENGINE riff drives
        # dimmer sublanes (the riff binders' dimmer_groups union). On
        # these the busked colour keeps its colour/shutter claims but
        # its STATIC dimmer write yields to the pattern (FLASH still
        # forces full), and claim-less engine groups get shutter-open
        # so the pattern can emit over the LIVE blackout floor.
        self._dimmer_groups_provider = dimmer_groups_provider
        self._fixture_maps: Dict = {}
        # Looks: how many beats each has run, and the channels of each
        # group that shows one.
        self._look_beats: Dict[str, float] = {}
        self._looks_at: Optional[float] = None
        self._look_plans: Dict[str, LookPlan] = {}

    def set_fixture_maps(self, fixture_maps) -> None:
        self._fixture_maps = dict(fixture_maps)

    # -- looks ---------------------------------------------------------------

    def _run_looks(self, state, now: float) -> None:
        """Move every look on by the time since the last frame, so a new
        tempo changes its speed and not its place."""
        last, self._looks_at = self._looks_at, now
        beats = max(0.0, now - (now if last is None else last)) \
            * state.bpm / 60.0
        self._look_beats = {
            look: self._look_beats[look]
            + (0.0 if look in state.paused_looks else beats)
            if look in self._look_beats else 0.0
            for look in set(state.looks.values())}
        for group in [g for g in self._look_plans if g not in state.looks]:
            del self._look_plans[group]

    def _look_plan(self, config, name: str, group) -> LookPlan:
        grid = group_grid(config, group)
        plan = self._look_plans.get(name)
        if plan is None or plan.grid is not grid \
                or plan.fixture_maps is not self._fixture_maps:
            plan = self._look_plans[name] = LookPlan(
                grid, list(group.fixtures), self._fixture_maps)
        return plan

    @staticmethod
    def _look_of(config, key: Optional[str]):
        """(look, speed, SavedLook or None) of a look id, None when there is
        none or its text or picture is no longer in the pool."""
        if not key or not key.startswith(POOL_PREFIX):
            return (key, 1.0, None) if key else None
        saved = config.look_pool.get(key[len(POOL_PREFIX):])
        return saved and (saved.look, parse_speed(saved.effect_speed), saved)

    # -- the arbiter layer contract -----------------------------------------

    def render(self, now: float) -> Frame:
        # Render from a per-frame copy: the UI thread mutates LiveState
        # while this runs on the arbiter thread (BuskStateSnapshot).
        state = BuskStateSnapshot(self._state)
        config = self._config_provider()
        # The engine's slot frame (running riffs/intensity FX/shapes)
        # is the layer's BASE: explicit busk writes below overlay it,
        # so a touched swatch beats a running riff on that group while
        # the riff keeps every other claim.
        engine_frame: Frame = self._engine.render(now) \
            if self._engine is not None else {}
        self._run_looks(state, now)
        if config is None or not self._fixture_maps:
            return engine_frame

        # The active SCENE (LiveState.scene): a whole-rig look claiming
        # its listed groups, selection-independent, BELOW explicit
        # swatches - a touched swatch on a group overrides the scene on
        # that group. A scene without a colour (data shell) or an
        # unknown key renders nothing.
        scene_hex = ""
        scene_groups: set = set()
        scene_positions: dict = {}
        if state.scene and self._scene_provider is not None:
            scene = self._scene_provider(state.scene)
            if scene is not None:
                if getattr(scene, "color", ""):
                    scene_hex = scene.color
                    scene_groups = set(getattr(scene, "groups", ()) or ())
                # Scene aims (2026-07-17): the scene's per-group mover
                # positions apply while it is staged, released with it.
                # Independent of the colour (an aim-only scene works).
                scene_positions = dict(
                    getattr(scene, "positions", None) or {})

        # Groups a MOVEMENT SHAPE currently covers: their held position
        # is the shape's anchor (rendered by the engine), so the static
        # busk aim is suppressed - it would overwrite the orbit.
        shape_groups = frozenset()
        if self._shape_groups_provider is not None:
            shape_groups = self._shape_groups_provider() or frozenset()

        # Groups whose engine riff drives dimmer sublanes: the busked
        # colour's STATIC dimmer yields to the running pattern there,
        # and claim-less groups still get their shutter opened below.
        engine_dimmer_groups = frozenset()
        if self._dimmer_groups_provider is not None:
            engine_dimmer_groups = self._dimmer_groups_provider() \
                or frozenset()

        claimed_groups = []
        position_groups = []
        colour_fx = state.colour_fx
        for group_name, group in list(
                (getattr(config, "groups", None) or {}).items()):
            has_swatch = group_name in state.colours
            has_scene = bool(scene_hex) and group_name in scene_groups
            has_flash = group_name in state.flash
            has_fx = group_name in colour_fx
            has_look = self._look_of(
                config, state.looks.get(group_name)) is not None
            if has_swatch or has_scene or has_flash or has_fx or has_look:
                claimed_groups.append(
                    (group_name, group, has_swatch or has_scene or has_fx))
            # An explicitly held position beats the staged scene's aim.
            position_id = state.positions.get(group_name) \
                or scene_positions.get(group_name)
            if position_id and group_name not in shape_groups \
                    and group_has_movers(group):
                position_groups.append((group, position_id))
        if not claimed_groups and not position_groups \
                and not engine_dimmer_groups:
            return engine_frame

        strobe_open = True
        if state.strobe_on:
            frequency = STROBE_MIN_HZ + (STROBE_MAX_HZ - STROBE_MIN_HZ) \
                * (state.strobe_rate / 100.0)
            strobe_open = (now * frequency) % 1.0 < 0.5

        # Seed the buffers with the engine frame; busk writes overlay.
        values: Dict[int, bytearray] = {
            u: bytearray(v) for u, (v, _m) in engine_frame.items()}
        masks: Dict[int, bytearray] = {
            u: bytearray(m) for u, (_v, m) in engine_frame.items()}

        def _write(fixture_map, offsets, value) -> None:
            universe = fixture_map.universe
            if universe not in values:
                values[universe] = bytearray(512)
                masks[universe] = bytearray(512)
            for offset in offsets:
                _, channel = fixture_map.get_absolute_address(offset)
                if 0 <= channel < 512:
                    values[universe][channel] = max(0, min(255, int(value)))
                    masks[universe][channel] = 1

        for group_name, group, has_colour in claimed_groups:
            level = state.group_level_local(group_name)
            effective = level if strobe_open else 0.0
            # A COLOUR FX on the group is a procedural colour that
            # overrides the swatch/scene (a deliberate "cycle this
            # group" touch); computed per fixture in the loop below.
            fx_id = colour_fx.get(group_name)
            primary_hex, secondary_hex = (None, None)
            if has_colour and not fx_id:
                if group_name in state.colours:      # swatch beats scene
                    primary_hex, secondary_hex = self._swatch_colors.get(
                        state.colours[group_name], (None, None))
                else:
                    primary_hex, secondary_hex = scene_hex, None
            # FLASH always forces full; otherwise an engine dimmer
            # pattern on this group shows through the busked colour
            # (the static dimmer write would pin the pattern flat -
            # the bench finding behind live-output phase 5's fix).
            dimmer_yields = group_name in engine_dimmer_groups \
                and group_name not in state.flash

            look = self._look_of(config, state.looks.get(group_name))
            if look:
                look, speed, saved = look
                self._look_plan(config, group_name, group).write(
                    values, masks, look,
                    self._look_beats[state.looks[group_name]] * speed,
                    _hex_to_rgb(primary_hex or "#FFFFFF"),
                    _hex_to_rgb(secondary_hex) if secondary_hex else None,
                    effective, full=group_name in state.flash,
                    keep_dimmer=dimmer_yields,
                    hue_from=now / RAINBOW_PERIOD_S if fx_id else None,
                    saved=saved)
                continue

            fixtures = sorted(getattr(group, "fixtures", None) or [],
                              key=lambda f: f.x)
            for index, fixture in enumerate(fixtures):
                fixture_map = channel_map_of(self._fixture_maps, fixture)
                if fixture_map is None:
                    continue

                if fx_id == "rainbow":
                    red, green, blue = _rainbow_rgb(now, index, len(fixtures))
                elif has_colour and primary_hex:
                    hex_color = secondary_hex \
                        if (secondary_hex and index % 2) else primary_hex
                    red, green, blue = _hex_to_rgb(hex_color)
                elif not fixture_map.dimmer_channels:
                    # Flash-only on a dimmerless fixture: white flash.
                    red, green, blue = (255, 255, 255)
                else:
                    red = green = blue = None   # no colour claim

                if fixture_map.dimmer_channels:
                    if not dimmer_yields:
                        _write(fixture_map, fixture_map.dimmer_channels,
                               round(255 * effective))
                    colour_scale = 1.0
                else:
                    # Colour IS the intensity on dimmerless fixtures.
                    colour_scale = effective

                if red is not None:
                    _write(fixture_map, fixture_map.red_channels,
                           round(red * colour_scale))
                    _write(fixture_map, fixture_map.green_channels,
                           round(green * colour_scale))
                    _write(fixture_map, fixture_map.blue_channels,
                           round(blue * colour_scale))
                    # White rides along only for pure white; CMY is the
                    # inverse of RGB; the remaining colour attributes are
                    # claimed to zero so the show below cannot tint the
                    # busk colour.
                    white = 255 if (red, green, blue) == (255, 255, 255) \
                        else 0
                    _write(fixture_map, fixture_map.white_channels,
                           round(white * colour_scale))
                    _write(fixture_map, fixture_map.cyan_channels,
                           round((255 - red) * colour_scale))
                    _write(fixture_map, fixture_map.magenta_channels,
                           round((255 - green) * colour_scale))
                    _write(fixture_map, fixture_map.yellow_channels,
                           round((255 - blue) * colour_scale))
                    for attr in ("amber_channels", "uv_channels",
                                 "lime_channels"):
                        _write(fixture_map, getattr(fixture_map, attr), 0)
                    # Wheel-only fixtures (no RGB emitters, e.g. the
                    # Hero Spot 60) show the swatch by steering the
                    # colour wheel to the nearest slot - the same
                    # mapping playback uses. A slot is a position, not
                    # an intensity: never scaled. Fixtures WITH RGB
                    # keep their wheel untouched (open/white floor).
                    if not (fixture_map.red_channels
                            or fixture_map.green_channels
                            or fixture_map.blue_channels):
                        _write(fixture_map, fixture_map.color_wheel_channels,
                               rgb_to_color_wheel(red, green, blue))

                # Open the shutter so movers actually emit; the strobe
                # chop happens on the dimmer, not the shutter channel.
                for offset, value in fixture_map.shutter_open.items():
                    _write(fixture_map, [offset], value)

        # Engine-driven dimmer groups WITHOUT a busk claim still need
        # their shutter opened: the LIVE blackout floor claims nothing,
        # so a riff's dimmer pattern on a shutter fixture would pump
        # against a closed shutter and never emit.
        claimed_names = {name for name, _g, _c in claimed_groups}
        for group_name in engine_dimmer_groups - claimed_names:
            group = (getattr(config, "groups", None) or {}).get(group_name)
            for fixture in (getattr(group, "fixtures", None) or []):
                fixture_map = channel_map_of(self._fixture_maps, fixture)
                if fixture_map is not None:
                    for offset, value in fixture_map.shutter_open.items():
                        _write(fixture_map, [offset], value)

        # -- position palettes: aim each group's movers at its target --
        # A fixture in several position-holding groups is written once
        # per group in config-group order - later groups win, same
        # lane-order-wins call as the colour pass above.
        if position_groups:
            presets_by_id = {p.preset_id: p
                             for p in compute_presets(config)}
            for group, position_id in position_groups:
                for fixture in (getattr(group, "fixtures", None) or []):
                    fixture_map = channel_map_of(self._fixture_maps, fixture)
                    if fixture_map is None:
                        continue
                    aim_fixture_at_position(_write, config, presets_by_id,
                                            position_id, fixture,
                                            fixture_map)

        return {u: (bytes(values[u]), bytes(masks[u])) for u in values}
