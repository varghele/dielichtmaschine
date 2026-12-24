"""Another source of made-up shows for the prepared table, written by whoever
checked it and not by whoever built it. scripts/random_shows.py plays one
well patched rig; here the rig itself is made up: every definition and mode
in custom_fixtures, any orientation, lamps in several groups or none,
overlapping addresses, lamps over the end of a universe, deleted universes.
The song jumps onto the edges of its blocks, back, and into pauses.

    python scripts/random_rigs.py 0 200 [--silent] [--only edits,live,...]

``--silent``: nobody tells of the edits. Stops a show at its first wrong
frame and says which lamp it was and what had happened before.

Seen here and left as it is, only for lamps on the same channels: while one
colour block fades into another, a pixel bar without a dimmer that is patched
twice may follow the pattern of the one or of the other, and a channel that is
the pan of one lamp and the red of another fades like only one of them. And
where two poses of a real yoke are equally near, the last bit decides: the
beam is the same, the head may take the other way round."""
from __future__ import annotations

import argparse
import copy
import dataclasses
import os
import random
import sys
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "..")))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from config.models import (  # noqa: E402
    ColourBlock, Configuration, DimmerBlock, Fixture, FixtureGroup,
    FixtureMode, LightBlock, LightLane, MatrixGrid, MovementBlock, PauseLook,
    SavedLook, ShowPart, Song, SpecialBlock, Spot, StageElement,
    TimelineData, Universe)
from demos.generate_rigs import scan_custom_fixtures  # noqa: E402
from effects.dimmer_effects import DIMMER_REGISTRY  # noqa: E402
from effects.movement_effects import MOVEMENT_REGISTRY  # noqa: E402
from effects.spread import SPREADS  # noqa: E402
from scripts.frame_referee import SONG, off_by  # noqa: E402
from scripts.frame_referee_cases import CONTENT, LOOKS  # noqa: E402
from scripts.frame_referee_table import Program, Table  # noqa: E402
from scripts.random_shows import SWATCHES  # noqa: E402
from scripts.random_shows import Steady as _Steady  # noqa: E402
from utils.artnet.arbiter import universe_mapping_from_config  # noqa: E402
from utils.artnet.look_writer import LookPlan  # noqa: E402

ALL = ("edits", "live", "pause", "limit", "patch", "tempo", "hold")
EFFECT_SPEEDS = ("1", "2", "4", "1/2", "1/4", "3", "nonsense")
HEAL = 130          # frames after the last edit nobody told of
_definitions = {}


class Steady(_Steady):
    """Today's output, without a second flaw: while a look fades it dims two
    lamps on one address twice. (A look that stands dims them once.)"""

    def frame(self, position, now):
        light = LookPlan.fixture_light

        def once(plan, layers, number):
            rows = plan.dimmers.rows
            last = {(r.universe, r.channel): r.fixture for r in rows}
            return {offset: value for offset, value in light(
                plan, layers, number).items() if any(
                    r.fixture == number and r.offset == offset
                    and last[r.universe, r.channel] == number for r in rows)}
        with mock.patch.object(LookPlan, "fixture_light", once):
            return super().frame(position, now)


class Lanes(random.Random):
    """Draws rigs, songs, touches and edits."""

    def some(self, *choices):
        return self.choice(choices)

    def often(self, share) -> bool:
        return self.random() < share

    # -- the rig -------------------------------------------------------------

    def rig(self, wrong_patch: bool) -> Configuration:
        if not _definitions:
            _definitions.update(scan_custom_fixtures())
        config = Configuration(stage_width=12.0, stage_height=8.0)
        self.kinds = self.sample(sorted(_definitions), self.randint(2, 6))
        address = {}
        names = [f"G{n}" for n in range(self.randint(2, 7))]
        for name in names:
            config.groups[name] = FixtureGroup(
                name, [], default_mounting=self.some(
                    "hanging", "standing", "wall_left"),
                default_yaw=self.some(0.0, 0.0, 90.0, self.uniform(-180, 180)),
                default_pitch=self.some(0.0, 90.0, -90.0, 45.0),
                default_roll=self.some(0.0, 0.0, 90.0, 12.5),
                default_z_height=self.some(3.0, 6.5))
        for number in range(self.randint(5, 22)):
            key = self.choice(self.kinds)
            found = _definitions[key]
            mode = self.choice(found["modes"])
            universe = self.some(1, 1, 2, 3)
            start = address.get(universe, 1)
            address[universe] = start + mode["channels"]
            if wrong_patch and self.often(0.25):
                start = self.some(max(1, start - 7), 1, 505, 512)
                if self.often(0.6) and config.fixtures:
                    twin = self.choice(config.fixtures)
                    key = twin.manufacturer, twin.model
                    if key in _definitions:
                        found = _definitions[key]
                        mode = next(m for m in found["modes"]
                                    if m["name"] == twin.current_mode)
                        universe, start = twin.universe, twin.address
            fixture = Fixture(
                universe, start, *key, name=self.some(
                    f"Lamp {number}", f"Lamp {number}", "Same name"),
                current_mode=mode["name"], available_modes=[
                    FixtureMode(m["name"], m["channels"])
                    for m in found["modes"]],
                groups=self.sample(names, min(len(names), self.some(
                    1, 1, 1, 2, 3, 0))),
                type=found["type"] if self.often(0.85) else self.some(
                    "PAR", "BAR", "PIXELBAR", "SUNSTRIP", "WASH", "MH"),
                x=self.some(self.uniform(-6, 6), float(self.randint(-3, 3))),
                y=self.uniform(-4, 4), z=self.uniform(0, 7),
                yaw=self.uniform(-180, 180), pitch=self.uniform(-90, 90),
                roll=self.uniform(-180, 180),
                orientation_uses_group_default=self.often(0.6),
                z_uses_group_default=self.often(0.4),
                invert_pan=self.often(0.2), invert_tilt=self.often(0.2))
            if self.often(0.04):
                fixture.model = "Not in the library"
            config.fixtures.append(fixture)
            for name in fixture.groups:
                config.groups[name].fixtures.append(fixture)
        for group in config.groups.values():
            if self.often(0.4):
                group.matrix = self.matrix(group)
            self.shuffle(group.fixtures)
        for number in range(1, 4):
            if wrong_patch and self.often(0.2):
                config.removed_universes.append(number)
            else:
                config.universes[number] = Universe(number, "", {})
        for name in ("Mark", "Other"):
            config.spots[name] = self.spot(name)
        config.stage_elements.append(StageElement(
            "drum_riser", 1.0, 2.0, element_id="riser"))
        for name, content in CONTENT.items():
            config.look_pool[name] = SavedLook(
                effect_speed=self.some("1", "2"), **content)
        return config

    def twins(self, config) -> None:
        """Lamps that share an address on purpose: the same model."""
        for number in range(self.randint(1, 4)):
            one = self.choice(config.fixtures)
            other = copy.deepcopy(one)
            other.name = f"Twin {number}"
            other.x += self.uniform(-2, 2)
            config.fixtures.append(other)
            for name in other.groups:
                config.groups[name].fixtures.append(other)

    def matrix(self, group):
        return MatrixGrid(self.some("auto", "height", "depth"), {
            f.name: self.randrange(4) for f in group.fixtures
            if self.often(0.5)} if self.often(0.6) else {})

    def spot(self, name):
        return Spot(name, self.uniform(-6, 6), self.uniform(-5, 5),
                    self.some(0.0, self.uniform(0, 3)))

    # -- blocks --------------------------------------------------------------

    def moment(self) -> float:
        return self.some(self.randint(0, 40) / 4, self.randint(0, 40) / 4,
                         self.uniform(0, 10))

    def times(self) -> dict:
        start = self.moment()
        return {"start_time": start, "end_time": start + self.some(
            0.0, 0.01, 0.023, 0.1, 0.25, 0.5, 1.0, 1.0, 2.0, 2.5, 4.0, 4.0,
            90.0, self.uniform(0.3, 5))}

    def level(self) -> float:
        return self.some(0.0, 255.0, 255.0, 127.0, 1.0,
                         self.uniform(0, 255))

    def fades(self) -> dict:
        def one():
            return self.some(0.0, 0.0, 0.0, 0.25, 0.5, 1.0, 9.0,
                             self.uniform(0, 2))
        return {"ramp_in": one(), "ramp_out": one(),
                "crossfade": self.often(0.4)}

    def spread(self) -> dict:
        return {"spread": self.some("line", *SPREADS),
                "spread_mirror": self.often(0.3),
                "spread_blocks": self.some(1, 1, 2, 3)}

    def dimmer(self):
        return DimmerBlock(
            **self.times(), **self.fades(), **self.spread(),
            intensity=self.level(),
            effect_type=self.some(*DIMMER_REGISTRY, "static", "what"),
            effect_speed=self.some(*EFFECT_SPEEDS),
            direction=self.some("up", "down", "in", "out"),
            chase_scope=self.some("fixture", "global"),
            phase_offset_per_fixture=self.often(0.5),
            build_fraction=self.some(0.7, 0.2, 0.0, 1.0))

    def colour(self):
        return ColourBlock(
            **self.times(), **self.fades(),
            **(LOOKS[self.some(*LOOKS)] if self.often(0.45) else {}),
            effect_speed=self.some(*EFFECT_SPEEDS),
            second_color=self.some(None, [self.level() for _ in "rgb"]),
            color_mode=self.some("RGB", "Wheel", "HSV"),
            color_wheel_position=self.randrange(256),
            **{name: self.level() if self.often(share) else 0.0
               for name, share in (
                   ("red", .7), ("green", .7), ("blue", .7), ("white", .3),
                   ("amber", .3), ("cyan", .3), ("magenta", .3),
                   ("yellow", .3), ("uv", .3), ("lime", .3))})

    def movement(self):
        low, high = sorted((self.level(), self.level()))
        limits = {} if self.often(0.6) else {
            "pan_min": low, "pan_max": high, "tilt_max": max(high, 9.0)}
        return MovementBlock(
            **self.times(), **self.spread(), **limits,
            crossfade=self.often(0.5),
            effect_type=self.some(*MOVEMENT_REGISTRY, "what"),
            effect_speed=self.some(*EFFECT_SPEEDS),
            pan=self.level(), tilt=self.level(),
            pan_amplitude=self.some(0.0, 20.0, 50.0, 127.5),
            tilt_amplitude=self.some(0.0, 20.0, 50.0, 127.5),
            lissajous_ratio=self.some("1:2", "2:3", "4:3", "", "x:1"),
            phase_offset_enabled=self.often(0.5),
            phase_offset_degrees=self.some(0.0, 30.0, 90.0, 360.0, 400.0),
            target_spot_name=self.some(None, None, "Mark", "Other", "Gone"),
            target_plane_name=self.some(
                None, None, None, "Floor", "Ceiling", "Left", "Nowhere"),
            target_point=self.some(None, None, [
                self.uniform(-6, 6), self.uniform(-6, 6), 1.0]))

    def special(self):
        return SpecialBlock(
            **self.times(), gobo_index=self.some(0, 3, 10, 40),
            focus=self.level(), zoom=self.level(),
            prism_enabled=self.often(0.5))

    KINDS = ("dimmer", "colour", "movement", "special")

    def envelope(self):
        block = LightBlock(0.0, 10.0, "")
        for kind in self.KINDS:
            getattr(block, f"{kind}_blocks").extend(
                getattr(self, kind)() for _ in range(self.some(0, 1, 1, 2,
                                                               5)))
        return block

    def targets(self, config):
        chosen = self.sample(sorted(config.groups), min(
            len(config.groups), self.some(1, 1, 2, 3)))
        for n, name in enumerate(chosen):
            if self.often(0.2):
                chosen[n] = f"{name}:{self.randrange(4)}"
        if self.often(0.1):
            chosen.append(self.some(chosen[0], "No such group"))
        return chosen

    def lane(self, config, name):
        return LightLane(name, self.targets(config), muted=self.often(0.1),
                         solo=self.often(0.02), light_blocks=[
                             self.envelope() for _ in range(
                                 self.some(1, 1, 2, 0))])

    def show(self, only) -> Configuration:
        config = self.rig("patch" in only and self.often(0.4))
        if "twins" in only:
            self.twins(config)
        parts = [ShowPart(
            f"P{n}", "#4477cc", self.some("4/4", "3/4", "6/8"),
            self.some(60.0, 120.0, 120.0, 174.0, self.uniform(50, 200)),
            self.randint(1, 4), self.some("instant", "gradual")
            if "tempo" in only else "instant")
            for n in range(self.randint(1, 5))]
        config.songs[SONG] = Song(name=SONG, parts=parts,
                                  timeline_data=TimelineData(lanes=[
                                      self.lane(config, f"L{n}") for n
                                      in range(self.randint(1, 9))]))
        return config

    # -- where the song is ---------------------------------------------------

    def positions(self, config, frames, only) -> list:
        edges = [0.0]
        for lane in config.songs[SONG].timeline_data.lanes:
            for block in lane.light_blocks:
                for kind in self.KINDS:
                    for part in getattr(block, f"{kind}_blocks"):
                        edges += [part.start_time, part.end_time]
        found, at = [], self.some(0.0, self.uniform(0, 5))
        while len(found) < frames:
            for _ in range(self.some(3, 10, 25)):
                found.append(at)
                at += 1 / 44
            if self.often(0.1):
                found += [None] * self.some(1, 5)
            if self.often(0.7):
                at = self.choice(edges) + self.some(
                    0.0, 0.0, 1e-10, -1e-10, -1 / 44, 0.25, 0.5,
                    self.uniform(0, 1))
            elif self.often(0.3):
                at = self.some(0.0, -0.5, 60.0, 200.0, self.uniform(0, 12))
        return found[:frames]

    # -- the Live tab --------------------------------------------------------

    def touch(self, config) -> dict:
        from riffs.riff_library import RiffLibrary
        groups = list(config.groups)
        riffs = sorted(r for r in RiffLibrary().riffs
                       if r.startswith("intensity/"))

        def on_some(choices, share=0.4):
            return {g: self.choice(choices) for g in groups
                    if self.often(share)}
        looks = on_some([n for n in LOOKS if n not in CONTENT]
                        + [f"pool:{n}" for n in (*CONTENT, "gone")])
        intensities, shapes = on_some(riffs), on_some([*MOVEMENT_REGISTRY])
        running = [
            {"kind": "look", "key": key, "paused": self.often(0.4)}
            for key in sorted(set(looks.values()))]
        for kind, table in (("intensity", intensities), ("shape", shapes)):
            running += [{"kind": kind, "key": key, "groups": [
                g for g in table if table[g] == key],
                "paused": self.often(0.3)}
                for key in sorted(set(table.values()))]
        state = {
            "colours": on_some(SWATCHES), "looks": looks,
            "intensities": intensities, "shapes": shapes, "running": running,
            "positions": on_some((
                "preset:centre", "preset:fanout", "preset:element:riser",
                "mark:Mark", "mark:Other", "mark:Gone")),
            "colour_fx": on_some(["rainbow"], 0.2),
            "scene": self.some(None, None, "test/Amber", "test/White",
                               "test/Both", "test/Aim", "test/None"),
            "flash": set(on_some([1], 0.15)),
            "submasters": {g: self.some(100, 0, self.randrange(101))
                           for g in groups},
            "strobe_on": self.often(0.2), "strobe_rate": self.randrange(101),
            "blackout": self.often(0.15), "dbo": self.often(0.04),
            "grandmaster": self.some(100, 100, 50, 0, 1),
            "bpm": self.some(120.0, 90.0, 171.0),
            "shape_size": self.some(0.75, 2.0),
            "shape_stagger": self.some(0, 50, 100)}
        keep = self.sample(sorted(state), self.randint(1, len(state)))
        return {name: state[name] for name in keep}

    # -- edits ---------------------------------------------------------------

    EDITS = ("one value", "one value", "one value", "whole block", "drag",
             "add", "remove", "envelope", "undo", "targets", "mute", "solo",
             "order", "new lane", "drop lane", "tempo", "mark", "marks",
             "hang", "group", "matrix", "row", "member", "address",
             "universe", "stage size", "pool")
    #: Today a paused song then forgets what a dimmer lane left for a colour
    #: lane above it (random_shows.Steady), until it goes on.
    PLAYING = EDITS[EDITS.index("mark"):-1]

    def edit(self, engine, config, only=EDITS) -> str:
        """Change something, tell the engine and say what it was."""
        what = self.choice(only)
        song = config.songs[SONG]
        lanes = song.timeline_data.lanes
        lane = self.choice(lanes) if lanes else None
        if lane is None and what != "new lane":
            return ""
        note = f"{what} {lane.name if lane else ''}"
        if what in ("one value", "whole block", "drag", "add", "remove"):
            kind = self.choice(self.KINDS)
            if not lane.light_blocks:
                return ""
            blocks = getattr(self.choice(lane.light_blocks),
                             f"{kind}_blocks")
            if what == "add":
                blocks.insert(self.randint(0, len(blocks)),
                              getattr(self, kind)())
            elif not blocks:
                return ""
            elif what == "remove":
                blocks.remove(self.choice(blocks))
            elif what == "drag":
                block, by = self.choice(blocks), self.uniform(-1, 1)
                block.start_time += by
                block.end_time += by * self.some(0, 1)
                block.end_time = max(block.start_time, block.end_time)
            else:
                block, other = self.choice(blocks), getattr(self, kind)()
                fields = [f.name for f in dataclasses.fields(block)
                          if what == "whole block"
                          or f.name not in ("start_time", "end_time")]
                if what == "one value":
                    fields = [f for f in fields
                              if getattr(block, f) != getattr(other, f)]
                    fields = [self.choice(fields)] if fields else []
                for name in fields:
                    setattr(block, name, getattr(other, name))
                note += f" {kind} {fields if len(fields) < 3 else ''}"
            engine.edited("blocks", lane)
        elif what == "envelope":
            if lane.light_blocks and self.often(0.5):
                lane.light_blocks.pop()
            else:
                lane.light_blocks.append(self.envelope())
            engine.edited("blocks", lane)
        elif what == "undo":            # the blocks are other objects
            lane.light_blocks[:] = copy.deepcopy(lane.light_blocks)
            for envelope in lane.light_blocks[:1]:
                for block in envelope.dimmer_blocks:
                    block.intensity = self.level()
            engine.edited("blocks", lane)
        elif what == "targets":
            lane.fixture_targets = self.targets(config)
            engine.edited("targets", lane)
        elif what in ("mute", "solo", "order", "new lane", "drop lane"):
            if what == "mute":
                lane.muted = not lane.muted
            elif what == "solo":
                lane.solo = not lane.solo
            elif what == "order":
                self.shuffle(lanes)
            elif what == "new lane":
                lanes.insert(self.randint(0, len(lanes)),
                             self.lane(config, "new"))
            else:
                lanes.remove(lane)
            engine.edited("lanes")
        elif what == "tempo":
            self.choice(song.parts).bpm = self.uniform(60, 180)
            engine.edited("tempo")
        elif what == "pool":
            look = self.choice(list(config.look_pool.values()))
            look.effect_speed = self.some("1", "2", "1/2")
            look.look_text = self.some("A", "Hello", "")
            # The Live tab looks at it by itself.
        else:
            fixture = self.choice(config.fixtures)
            group = self.choice(list(config.groups.values()))
            told = "stage"
            if what == "mark":
                config.spots.update({"Mark": self.spot("Mark")}) \
                    if self.often(0.5) else setattr(
                        config.spots["Other"], "x", self.uniform(-5, 5))
            elif what == "marks":
                config.spots["Gone"] = self.spot("Gone")
            elif what == "hang":
                for name in self.sample(("x", "y", "z", "yaw", "pitch",
                                         "roll"), 2):
                    setattr(fixture, name, self.uniform(-5, 5))
                fixture.orientation_uses_group_default = self.often(0.5)
            elif what == "group":
                group.default_yaw = self.uniform(-180, 180)
                group.default_z_height = self.uniform(1, 8)
            elif what == "matrix":
                group.matrix = None if group.matrix else self.matrix(group)
            elif what == "row":
                if group.matrix and group.fixtures:
                    group.matrix.rows[self.choice(group.fixtures).name] = \
                        self.randrange(4)
            elif what == "stage size":
                config.stage_width = self.uniform(6, 20)
            else:
                told = "rig"
                if what == "member":
                    if fixture in group.fixtures:
                        group.fixtures.remove(fixture)
                        fixture.groups.remove(group.name)
                    else:
                        group.fixtures.append(fixture)
                        fixture.groups.append(group.name)
                elif what == "address":
                    fixture.address = self.randint(1, 480)
                else:
                    fixture.universe = self.some(1, 2, 3, 4)
                    config.universes.setdefault(
                        fixture.universe, Universe(fixture.universe, "", {}))
            if told == "rig":           # as the window does
                engine.rig.arbiter.set_universe_mapping(
                    universe_mapping_from_config(config))
            engine.edited(told)
        return note


def play_auto(seed: int, frames: int = 700) -> str:
    """The same for Auto mode, which hears made-up music and is played with:
    fills, colours, submasters, targets, another tempo."""
    from rudiments.registry import get_intensity_rudiments
    from audio.realtime_spectral import LiveFeatureFrame
    from autogen.spatial import compute_stage_planes
    configs = [Lanes(seed).show(("patch",)) for _ in range(2)]
    engines = [make(config, SONG) for make, config in zip(
        (Steady, Table), configs)]
    draw, happened = Lanes(seed + 10 ** 6), []
    step = draw.some(1 / 44, 1 / 20)

    def change(auto, config, d):
        group = d.choice(list(config.groups))
        what = d.some("bpm", "energy", "colour", "sub", "lock", "plane",
                      "fill", "music", "limit")
        if what == "bpm":
            auto.set_bpm(d.uniform(60, 180))
        elif what == "energy":
            auto.set_energy_sensitivity(d.uniform(0.2, 2))
        elif what == "colour":
            auto.set_color_override(d.some(None, (255, 0, 0), (9, 99, 255)))
        elif what == "sub":
            auto.set_group_submaster(group, d.some(0.0, 0.5, 1.0))
        elif what == "lock":
            auto.set_group_constraints(group, d.some(None, {d.choice(
                sorted(get_intensity_rudiments()))}))
        elif what == "plane":
            auto.set_target_plane(d.some(None, *compute_stage_planes(config)))
        elif what == "fill":
            auto.force_fill()
        elif what == "limit":
            auto.set_max_movement_speed(d.some(0.0, 60.0, 300.0))
        else:
            loud = d.random()
            for number in range(300):
                auto.on_feature_frame(LiveFeatureFrame(
                    number / 86, loud * d.random(), d.random(), loud,
                    d.random(), d.random(), loud, d.random(),
                    8000 * d.random()))
        return what
    try:
        for number in range(frames):
            now = 1000.0 + number * step
            shown, state, note = [], draw.getrandbits(60), ""
            acts = "auto" if draw.often(0.03) else "live" \
                if draw.often(0.01) else "off" if draw.often(0.003) else ""
            for engine, config in zip(engines, configs):
                engine.now = now
                if number == 1 or acts == "off" and number > 1:
                    engine.auto(None) if number > 1 else None
                    engine.auto(0.6)
                if acts == "auto" and number > 1:
                    with mock.patch("auto.engine.time.monotonic",
                                    lambda: now):
                        note = change(engine._auto._engine, config,
                                      Lanes(state))
                if acts == "live":
                    note = _touch(engine, config, Lanes(state))
                shown.append(engine.frame(None, now))
                if hasattr(engine, "after"):
                    engine.after()
            if acts:
                happened.append(f"{number}: {acts} {note or ''}")
            wrong = _compare(engines[0], shown, _overlaps(configs[0]))
            if wrong:
                return (f"frame {number}: {wrong}\n    after "
                        + " | ".join(happened[-6:]))
        return ""
    finally:
        for engine in engines:
            engine.close()


def _touch(engine, config, draw) -> None:
    """A look may be on whose text is no longer in the pool."""
    config.look_pool["gone"] = SavedLook(**CONTENT["text"])
    engine.live(**draw.touch(config))
    del config.look_pool["gone"]


def _overlaps(config) -> bool:
    """Two lamps on one channel: there today's output converts the yoke
    twice, so only the 3D view's frame is compared."""
    used = set()
    for fixture in config.fixtures:
        size = next((m.channels for m in fixture.available_modes
                     if m.name == fixture.current_mode), 1)
        own = {(fixture.universe, fixture.address + n) for n in range(size)}
        if used & own:
            return True
        used |= own
    return False


def _disputed(engine) -> set:
    """(wire universe, channel) that is not the same thing on two lamps: the
    pan of one is the red of another. No light is right there."""
    kinds, disputed = {}, set()
    for lamp in engine.rig.arbiter._fixture_maps.values():
        wire = engine.rig.arbiter._wire_universe(lamp.universe)
        for channel in range(lamp.base_address, 512):
            kind = [name for name, offsets in vars(lamp).items()
                    if name.endswith("_channels")
                    and channel - lamp.base_address in offsets]
            if kind and kinds.setdefault((wire, channel), kind) != kind:
                disputed.add((wire, channel))
        # A namesake at the same address counts as a copy of the lamp
        # (channel_map_of), also when it hangs somewhere else.
        one = lamp.fixture
        if any(f is not one and f.name == one.name
               and (f.universe, f.address) == (one.universe, one.address)
               for f in engine.rig.config.fixtures):
            disputed.update((wire, c) for c in range(
                lamp.base_address, 512) if (wire, c) in kinds)
    for lamp in engine.rig.arbiter._fixture_maps.values():
        wire = engine.rig.arbiter._wire_universe(lamp.universe)
        for coarse, fine in ((lamp.pan_channels, lamp.pan_fine_channels),
                             (lamp.tilt_channels, lamp.tilt_fine_channels)):
            pair = {(wire, lamp.base_address + o) for o in (*coarse, *fine)}
            if pair & disputed:
                disputed |= pair
    return disputed


def _lamp_at(engine, wire, channel) -> str:
    arbiter = engine.rig.arbiter
    found = []
    for lamp in arbiter._fixture_maps.values():
        if arbiter._wire_universe(lamp.universe) != wire:
            continue
        names = [name[:-9] for name, offsets in vars(lamp).items()
                 if name.endswith("_channels")
                 and channel - lamp.base_address in offsets]
        if names:
            found.append(f"{lamp.fixture.name} ({lamp.fixture.model}, "
                         f"{lamp.mode_name}, {lamp.fixture.type}) {names}")
    return "; ".join(found) or "no lamp"


def play(seed: int, only=ALL, frames: int = 260, silent: bool = False,
         edits=Lanes.EDITS, variant=Table) -> str:
    """What was wrong first, "" if nothing."""
    draws = [Lanes(seed) for _ in range(2)]
    configs = [draw.show(only) for draw in draws]
    engines = [make(config, SONG) for make, config in zip(
        (Steady, variant), configs)]
    engines[1].TELL = not silent
    draw = Lanes(seed + 10 ** 6)
    positions = draw.positions(configs[0], frames, only)
    happened, last_edit, held = [], -HEAL, False
    try:
        for number, position in enumerate(positions):
            now = 1000.0 + number / 44
            acts = []
            if "edits" in only and draw.often(0.12) and not (
                    silent and number > frames - HEAL - 40):
                chosen = [e for e in edits
                          if not held or e not in Lanes.PLAYING]
                acts.append(("edit", lambda e, c, d, chosen=chosen:
                             d.edit(e, c, chosen)))
            if "live" in only and draw.often(0.04):
                acts.append(("live", lambda e, c, d: _touch(e, c, d)))
            if "pause" in only and draw.often(0.02):
                acts.append(("pause look", lambda e, c, d: e.pause_look(
                    d.some(None, PauseLook(mode="warm_white", level=40),
                           PauseLook(mode="scene", scene="test/Both")))))
            if "limit" in only and draw.often(0.01):
                acts.append(("limit", lambda e, c, d: e.speed_limit(
                    d.some(0.0, 45.0, 180.0))))
            # Today a song paused right after a new patch holds the frame
            # from before it, at the old addresses.
            if "hold" in only and number \
                    and None not in positions[number - 1:number + 1] \
                    and draw.often(0.03) and not acts:
                held = not held
                acts.append(("hold", lambda e, c, d, h=held: e.hold(h)))
            for name, act in acts:
                state = draw.getrandbits(60)
                for engine, config in zip(engines, configs):
                    note = act(engine, config, Lanes(state))
                happened.append(f"{number}: {name} {note or ''}")
                if name == "edit":
                    last_edit = number
            if position is None:
                held = False
            shown = []
            for engine in engines:
                engine.now = now
                shown.append(engine.frame(position, now))
                if hasattr(engine, "after"):
                    engine.after()
            if silent and number - last_edit < HEAL:
                continue
            # Two heads on one address, each slowed down on its own: what
            # comes out depends on both, and stays for the next frames. So
            # does what a head did until an edit was noticed.
            if (_overlaps(configs[0]) or silent and last_edit >= 0) \
                    and engines[0].rig.player.dmx_manager \
                    ._max_pan_tilt_speed > 0:
                return ""
            wrong = _compare(engines[0], shown, _overlaps(configs[0]))
            if wrong:
                return (f"frame {number} at {position}: {wrong}\n    after "
                        + " | ".join(happened[-6:]))
        return ""
    finally:
        for engine in engines:
            engine.close()


def _compare(engine, shown, only_view: bool) -> str:
    pairs = np.array(engine.fine_pairs(), int).reshape(-1, 3)
    for name, expected, found in zip(("lamps", "3D view"), *shown):
        if only_view and name == "lamps":
            continue
        universes = sorted(expected)
        if universes != sorted(found):
            return f"{name}: universes {universes}, found {sorted(found)}"
        if expected == found or not universes:
            continue
        one, other = (np.array([[np.frombuffer(frame[u], np.uint8)
                                 for u in universes]])
                      for frame in (expected, found))
        for wire, channel in _disputed(engine) if only_view else ():
            if wire in universes and channel < 512:
                other[0, universes.index(wire), channel] = \
                    one[0, universes.index(wire), channel]
        off = off_by(one, other, pairs, universes, 1)[0]
        if off.any():
            places = np.argwhere(off)
            place, channel = places[0]
            return (f"{name}: {len(places)} channels, first {universes[place]}"
                    f"/{channel + 1}: {one[0, place, channel]} expected, "
                    f"{other[0, place, channel]} found, "
                    + _lamp_at(engine, universes[place], channel))
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=int)
    parser.add_argument("last", type=int)
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--program", action="store_true",
                        help="the output of the program, not the table alone")
    parser.add_argument("--auto", action="store_true", help="Auto mode")
    parser.add_argument("--only", default=",".join(ALL),
                        help="also: twins (lamps that share an address)")
    parser.add_argument("--edits", default=",".join(Lanes.EDITS))
    parser.add_argument("--frames", type=int, default=260)
    args = parser.parse_args()
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    wrong = 0
    for seed in range(args.first, args.last):
        try:
            found = play_auto(seed) if args.auto else play(
                seed, args.only.split(","), args.frames,
                args.silent, args.edits.split(","),
                Program if args.program else Table)
        except Exception as error:
            import traceback
            found = f"{type(error).__name__}: {error}\n" \
                + "".join(traceback.format_exc().splitlines(True)[-6:])
        if found:
            wrong += 1
            print(f"{seed}: {found}", flush=True)
    del app
    print(f"{args.last - args.first} shows, {wrong} wrong")
    return min(wrong, 1)


if __name__ == "__main__":
    sys.exit(main())
