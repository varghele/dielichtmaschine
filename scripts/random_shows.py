"""Made-up shows with everything in them and random edits: today's output and
the prepared table (utils/frame_table) must make the same light.

    python scripts/random_shows.py 0 200 [--silent]

plays the shows with the seeds 0 to 199 and names those that differ.
``--silent``: nobody tells of the edits, and some time after the last of them
the light must be right again. tests/unit/test_frame_table.py plays a few."""
from __future__ import annotations

import argparse
import os
import random
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "..")))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from config.models import (  # noqa: E402
    ColourBlock, DimmerBlock, LightBlock, LightLane, MovementBlock,
    SavedLook, ShowPart, Song, SpecialBlock, Spot, TimelineData)
from demos.generate_large_rig import build_large_rig  # noqa: E402
from effects.dimmer_effects import DIMMER_REGISTRY  # noqa: E402
from effects.movement_effects import MOVEMENT_REGISTRY  # noqa: E402
from effects.spread import SPREADS  # noqa: E402
from scripts.frame_referee import SONG, Case, Today, compare, play  # noqa: E402
from scripts.frame_referee_cases import CONTENT, LOOKS  # noqa: E402
from scripts.frame_referee_table import Program, Silent, Table  # noqa: E402

SWATCHES = ("white", "red", "red_cyan", "mag_amber", "blue")
FRAMES, PER_SECOND = 170, 17
HEALED = 120                    # --silent: compared from this frame on


class Maker:
    """Blocks that overlap, fade, crossfade and lie inside each other."""

    def __init__(self, seed: int):
        self.draw = random.Random(seed)
        self.some = self.draw.choice

    def times(self):
        start = round(self.draw.uniform(0, 7), 2)
        return {"start_time": start,
                "end_time": start + self.some((0.5, 1.5, 3.0))}

    def fades(self):
        some = self.some
        return {"ramp_in": some((0, 0, 0.4, 3.0)), "ramp_out": some(
            (0, 0, 0.6)), "crossfade": self.draw.random() < 0.4}

    def spread(self):
        some = self.some
        return {"spread": some(SPREADS), "spread_mirror": some((True, False)),
                "spread_blocks": some((1, 2))}

    def dimmer(self):
        some = self.some
        return DimmerBlock(
            **self.times(), **self.fades(), **self.spread(),
            intensity=some((255.0, 130.5)),
            effect_type=some([*DIMMER_REGISTRY, "unknown"]),
            effect_speed=some(("1", "2", "1/2", "4")),
            direction=some(("up", "down", "in", "out")),
            chase_scope=some(("fixture", "global")),
            phase_offset_per_fixture=some((True, False)),
            build_fraction=some((0.7, 0.3)))

    def colour(self):
        some = self.some
        look = LOOKS[some([*LOOKS])] if self.draw.random() < 0.4 else {}
        return ColourBlock(
            **self.times(), **self.fades(), **look,
            effect_speed=some(("1", "2", "1/2")),
            second_color=some((None, [0.0, 90.0, 255.0])),
            color_mode=some(("RGB", "RGB", "Wheel")),
            color_wheel_position=self.draw.randrange(256), **{
                name: some((0.0, 0.0, 77.7, 255.0)) for name in (
                    "red", "green", "blue", "white", "amber", "cyan",
                    "magenta", "yellow", "uv", "lime")})

    def movement(self):
        some, draw = self.some, self.draw
        return MovementBlock(
            **self.times(), **self.spread(), crossfade=draw.random() < 0.4,
            effect_type=some([*MOVEMENT_REGISTRY]),
            effect_speed=some(("1", "4", "1/2")), pan=draw.uniform(0, 255),
            tilt=draw.uniform(0, 255), pan_min=some((0.0, 60.0)),
            tilt_max=some((255.0, 180.0)), pan_amplitude=some((20.0, 90.0)),
            lissajous_ratio=some(("1:2", "3:4", "bad")),
            phase_offset_enabled=some((True, False)),
            phase_offset_degrees=some((15.0, 90.0)),
            target_spot_name=some((None, None, "Mark", "Gone")),
            target_plane_name=some((None, None, "Floor", "Front")),
            target_point=some((None, [1.0, -4.0, 1.0])))

    def special(self):
        return SpecialBlock(
            **self.times(), gobo_index=self.draw.randrange(12),
            focus=self.some((3.7, 90.0)), zoom=self.draw.uniform(0, 255),
            prism_enabled=self.some((True, False)))

    KINDS = ("dimmer", "colour", "movement", "special")

    def light_block(self):
        block = LightBlock(start_time=0, end_time=10, effect_name="")
        for kind in self.KINDS:
            getattr(block, f"{kind}_blocks").extend(
                getattr(self, kind)() for _ in range(self.draw.randrange(4)))
        return block

    def lane(self, name, groups):
        return LightLane(
            name, self.draw.sample(groups, self.some((1, 1, 2, 4))),
            muted=self.draw.random() < 0.1, light_blocks=[
                self.light_block() for _ in range(self.some((1, 2)))])

    def show(self):
        config, some = build_large_rig(3), self.some
        config.spots["Mark"] = Spot("Mark", 1.0, -2.0, 1.0)
        for name, content in CONTENT.items():
            config.look_pool[name] = SavedLook(effect_speed="2", **content)
        for fixture in self.draw.sample(config.fixtures, 12):
            fixture.invert_pan = some((False, True))
            fixture.invert_tilt = some((False, True))
        groups = list(config.groups)
        lanes = [self.lane(f"L{n}", groups) for n in range(10)]
        lanes[3].fixture_targets.append(f"{groups[0]}:1")
        config.songs[SONG] = Song(name=SONG, parts=[
            ShowPart("A", "#4477cc", "4/4", 120.0, 2, "instant"),
            ShowPart("B", "#4477cc", "3/4", some((90.0, 133.0)), 3, some(
                ("gradual", "instant"))),
            ShowPart("C", "#4477cc", "4/4", 128.0, 8, "instant")],
            timeline_data=TimelineData(lanes=lanes))
        return config

    # -- what happens while it plays -----------------------------------------

    def touch(self, config) -> dict:
        """Something on the Live tab."""
        from riffs.riff_library import RiffLibrary
        draw, some, groups = self.draw, self.some, list(config.groups)
        riffs = sorted(r for r in RiffLibrary().riffs
                       if r.startswith("intensity/"))

        def on_some(choices, share=0.5):
            return {g: some(choices) for g in groups if draw.random() < share}
        state = {
            "colours": on_some(SWATCHES),
            "looks": on_some([n for n in LOOKS if n not in CONTENT]
                             + [f"pool:{n}" for n in CONTENT]),
            "intensities": on_some(riffs), "shapes": on_some(
                [*MOVEMENT_REGISTRY]),
            "positions": on_some(("preset:centre", "preset:cross",
                                  "mark:Mark", "mark:Gone")),
            "colour_fx": on_some(["rainbow"], 0.2),
            "scene": some((None, "test/Amber", "test/Both", "test/Aim")),
            "flash": set(on_some([1], 0.2)),
            "submasters": {g: draw.randrange(101) for g in groups},
            "strobe_on": draw.random() < 0.3,
            "blackout": draw.random() < 0.2,
            "strobe_rate": draw.randrange(101),
            "grandmaster": some((100, 100, 63)),
            "shape_stagger": some((0, 40)), "dbo": draw.random() < 0.05}
        return {name: state[name] for name in draw.sample(
            sorted(state), draw.randrange(3, len(state)))}

    def edit(self, engine, config) -> None:
        """Something in the project."""
        draw, some = self.draw, self.some
        lanes = config.songs[SONG].timeline_data.lanes
        lane = some(lanes)
        what = some(("set", "set", "drag", "add", "remove", "targets", "mute",
                     "order", "new lane", "tempo", "mark", "hang", "group",
                     "address"))
        if what in ("set", "drag", "add", "remove"):
            kind = some(self.KINDS)
            if not lane.light_blocks:
                return
            blocks = getattr(some(lane.light_blocks), f"{kind}_blocks")
            if what == "add" or not blocks:
                blocks.append(getattr(self, kind)())
            elif what == "remove":
                blocks.remove(some(blocks))
            elif what == "drag":
                block, by = some(blocks), some((-0.3, 0.05, 0.7))
                block.start_time += by
                block.end_time += by
            else:
                block = some(blocks)
                for name, value in vars(getattr(self, kind)()).items():
                    if name not in ("start_time", "end_time"):
                        setattr(block, name, value)
            return engine.edited("blocks", lane)
        if what == "targets":
            lane.fixture_targets = draw.sample(list(config.groups), 2)
            return engine.edited("targets", lane)
        if what in ("mute", "order", "new lane"):
            if what == "mute":
                lane.muted = not lane.muted
            elif what == "order":
                lanes.append(lanes.pop(0))
            else:
                lanes.insert(2, self.lane("new", list(config.groups)))
            return engine.edited("lanes")
        if what == "tempo":
            some(config.songs[SONG].parts).bpm = some((80.0, 117.0, 150.0))
            return engine.edited("tempo")
        fixture = some(config.fixtures)
        if what == "mark":
            config.spots["Mark"].x = draw.uniform(-4, 4)
        elif what == "hang":
            fixture.x, fixture.z = draw.uniform(-6, 6), draw.uniform(1, 7)
        elif what == "group":
            group = some(list(config.groups.values()))
            group.default_yaw = some((0.0, 40.0, 180.0))
        else:
            other = some([f for f in config.fixtures
                          if (f.manufacturer, f.model, f.current_mode) ==
                          (fixture.manufacturer, fixture.model,
                           fixture.current_mode)])
            for name in ("universe", "address"):
                one, two = getattr(fixture, name), getattr(other, name)
                setattr(fixture, name, two)
                setattr(other, name, one)
            return engine.edited("rig")
        engine.edited("stage")


def make_case(seed: int, edits: bool = True, live: bool = True,
              until: int = FRAMES) -> Case:
    """The same one every time. Edits draw from a source of their own, for
    each engine from the start."""
    def build():
        maker = Maker(seed)
        config = maker.show()
        case.live = {n: (lambda _config, state=maker.touch(config): state)
                     for n in (0, 40, 70, 110, 140)} if live else {}
        changes = Maker(seed + 1_000_000)
        case.acts = {n: changes.edit for n in range(8, until, 9)} \
            if edits else {}
        return config
    case = Case(build, [None if live and n % 90 > 70 else n / PER_SECOND
                        for n in range(FRAMES)], step=1 / PER_SECOND)
    return case


class Steady(Today):
    """Today's output, without the one frame it is wrong for after a fixture
    was moved: with the new channel maps it forgets the levels a dimmer lane
    left for a colour lane above it, whose lamps then flash up."""

    def edited(self, what, lane=None) -> None:
        manager, name = self.rig.player.dmx_manager, "_segment_intensities"
        kept = {key: getattr(lamp, name) for key, lamp
                in manager.fixture_maps.items() if hasattr(lamp, name)}
        super().edited(what, lane)
        if what == "stage":
            for key, levels in kept.items():
                setattr(manager.fixture_maps[key], name, levels)


def difference(case: Case, engine=Table, tolerance: int = 1, first=0):
    """What the referee says about the first wrong frame from ``first`` on,
    None if all are right."""
    played = []
    for make in (Steady, engine):
        config = case.build()
        one = make(config, case.song)
        try:
            played.append(play(one, case, config))
            pairs = np.array(one.fine_pairs()).reshape(-1, 3)
        finally:
            one.close()
    expected = {**played[0], "pairs": pairs, "positions": np.array(
        [np.nan if p is None else p for p in case.positions])}
    found = played[1]
    for name in ("node", "viewer"):
        expected[name], found[name] = expected[name][first:], \
            found[name][first:]
    expected["positions"] = expected["positions"][first:]
    verdict = compare(expected, found, tolerance)
    return None if verdict["correct"] else verdict


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=int)
    parser.add_argument("last", type=int)
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--program", action="store_true",
                        help="the output of the program, not the table alone")
    parser.add_argument("--no-edits", action="store_true")
    args = parser.parse_args()
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    wrong = 0
    for seed in range(args.first, args.last):
        if args.silent:
            found = difference(make_case(seed, until=HEALED // 2), Silent,
                               first=HEALED)
        else:
            found = difference(make_case(seed, not args.no_edits),
                               Program if args.program else Table)
        if found is not None:
            wrong += 1
            print(f"{seed}: {found['frames']} frames, {found['first']}",
                  flush=True)
    del app
    print(f"{args.last - args.first} shows, {wrong} wrong")
    return min(wrong, 1)


if __name__ == "__main__":
    sys.exit(main())
