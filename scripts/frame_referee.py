"""Is another way to calculate the light still the same light, and is it
faster? (docs/profiling-plan.md, "How we work on it")

    record FOLDER       keep today's output of all cases, as the reference
    check FOLDER        the same cases again: correct, or wrong starting where
    time                today's code and a variant in turns, frame by frame
    score FOLDER        check, and if it is correct time, then one line
                        in the results list
    board               the results list
    scale               one engine at many sizes: how the time grows, and
                        what that means for 400 universes

A variant is a class like ``Today`` below, named with
``--engine module:Class``; the prepared table of utils/frame_table alone is
``scripts.frame_referee_table:Table``, the output of the program with the
table in it ``scripts.frame_referee_table:Program``, the same with the output
in a process of its own ``scripts.frame_referee_table:InProcess``. A variant that changes the program itself needs no
class: record in the untouched checkout, then check and score in the changed
one with ``--against PATH``, the folder of the untouched one.

Nothing is sent anywhere: the packets are taken where they would leave. So
all of this also runs on a computer without a screen or a network, several
at the same time. Only times need a quiet computer; on a busy one go by
"cpu", the work of the thread itself.

A channel may be off by ``--tolerance`` (default 1), 16 bit pan and tilt by
as many 1/65535. With ``--tolerance 0`` every bit has to match.
"""
from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import importlib
import itertools
import json
import os
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional, Tuple
from unittest import mock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

import numpy as np  # noqa: E402

from config.models import (  # noqa: E402
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane,
    MovementBlock, Scene, ShowPart, Song, TimelineData,
)
from demos.generate_large_rig import (  # noqa: E402
    SONG, build_large_rig, build_large_show,
)
from effects.dimmer_effects import DIMMER_REGISTRY  # noqa: E402
from effects.looks import LOOK_REGISTRY  # noqa: E402
from effects.movement_effects import MOVEMENT_REGISTRY  # noqa: E402
from effects.spread import SPREADS, TRAVELLING  # noqa: E402

FPS = 44
TODAY = "scripts.frame_referee:Today"
BOARD = os.path.expanduser(os.environ.get(
    "LM_BOARD", "~/.cache/lichtmaschine-desk-tools/results.jsonl"))
DEMOS = ("band_midsize", "club_band", "dj_edm", "festival_mainstage",
         "theatre_static")

#: Universe number on the wire -> its 512 values.
Universes = Dict[int, bytes]


# -- the interface -----------------------------------------------------------

class Today:
    """The classic calculation, layer by layer and lamp by lamp
    (LM_LIGHT_ENGINE=classic), and the interface every variant has to offer.
    What the program does by itself is ``scripts.frame_referee_table:Program``.

    Built once for a project and a song (that may take its time). Then
    ``live`` whenever something changes on the Live tab, and ``frame`` for
    each frame, in order. One that works ahead between two frames has a
    method ``after`` for that."""

    #: utils/artnet/light_engine.py
    ENGINE = "classic"
    REMOTE = False

    def __init__(self, config: Configuration, song: str):
        from scripts.benchmark_universes import Rig
        self.rig = Rig(config, song=song, engine=self.ENGINE,
                       remote=self.REMOTE)
        self.rig.arbiter.start = lambda owner="": None      # no loop here
        self.rig.live._scene_provider = scenes_of(config).get
        self.now, self.song = 0.0, song
        self._auto = self._checklist = self._pause = None
        self.node: Universes = {}
        self.viewer: Universes = {}
        self.rig.sender.send_dmx = self._keep(self.node)
        self.rig.mirror.send_dmx = self._keep(self.viewer)

    @staticmethod
    def _keep(into: Universes):
        def send_dmx(universe, values, force=False):
            into[universe] = bytes(values)
            return True
        return send_dmx

    def live(self, **state) -> None:
        """Values of the Live tab (gui/tabs/live_tab.LiveState), by name."""
        rig = self.rig
        for name, value in state.items():
            if not hasattr(rig.state, name):
                raise AttributeError(f"the Live tab has no {name!r}")
            setattr(rig.state, name, value)
        rig.sync_live()
        rig.arbiter.set_grandmaster(rig.state.grandmaster)
        rig.arbiter.set_dbo(rig.state.dbo)
        rig.arbiter.set_blackout(rig.state.blackout, [
            f for g in rig.state.flash for f in rig.config.groups[g].fixtures])

    # What else can reach the lamps. ``now``: the clock time of the frame
    # that follows.

    def hold(self, on: bool) -> None:
        """The song is paused, or goes on."""
        (self.rig.player.pause_playback if on
         else self.rig.player.start_playback)()

    def speed_limit(self, degrees: float) -> None:
        for player in (self.rig.player, self._auto):
            if player is not None:
                player.dmx_manager.set_max_pan_tilt_speed(degrees)

    def pause_look(self, look) -> None:
        """The light between two songs (config.models.PauseLook or None)."""
        if self._pause is None:
            from utils.artnet.pause_layer import PauseLookLayer
            self._pause = PauseLookLayer(
                lambda: self.rig.config, scenes_of(self.rig.config).get)
            self.rig.arbiter.set_pause_look_layer(self._pause)
        self._pause.activate(look)

    def preflight(self, state: Optional[dict], rgb=0, special=0, focus=None,
                  zoom=None) -> None:
        """An item of the pre-flight checklist; None: closed."""
        from utils.artnet.preflight_layer import PreflightRigLayer
        if self._checklist is None:
            self._checklist = PreflightRigLayer(
                lambda: self.rig.config, self.rig.player.dmx_manager
                .fixture_maps)
        layer = self._checklist
        if state is None:
            return layer.detach()
        if not layer.attach(self.rig.arbiter):
            raise RuntimeError("the song still plays")
        layer.arm(state)
        layer.set_rgb_step(rgb)
        layer.set_special_step(special)
        layer.set_capture_levels(focus, zoom)

    def auto(self, energy: Optional[float]) -> None:
        """Auto mode, hearing music of that energy; None: off."""
        from auto.dmx_output import AutoDMXController
        if energy is None:
            return self._auto.stop()
        if self._auto is None:
            self._auto = AutoDMXController(
                self.rig.config, self.rig.player.fixture_definitions,
                self.rig.sender.target_ip, arbiter=self.rig.arbiter)
            self._auto.set_engine(auto_engine(self.rig.config, energy))
        with mock.patch("auto.engine.time",
                        SimpleNamespace(monotonic=lambda: self.now)):
            if not self._auto.start():
                raise RuntimeError("the song still plays")

    def edited(self, what: str, lane=None) -> None:
        """The project was changed: "blocks" or "targets" of a lane, "lanes",
        "tempo", "stage" (marks, fixtures moved) or "rig"."""
        player = self.rig.player
        if what == "tempo":
            player.dmx_manager.song_structure.load_from_show_parts(
                self.rig.config.songs[self.song].parts)
        elif what in ("stage", "rig"):
            player.update_fixtures(force=True)
            for binder in self.rig.binders:
                binder.restage()

    def frame(self, position: Optional[float], now: float
              ) -> Tuple[Universes, Universes]:
        """What goes to the lamps and what goes to the 3D view at the clock
        time ``now``; ``position`` in the song, None while it stands still."""
        rig = self.rig
        if position is None:
            rig.player.stop_playback()
        else:
            rig.position = position
            if rig.arbiter.playback_slot_owner() is None:
                rig.player.output_enabled = True
                rig.player.start_playback()
        self.node.clear()
        self.viewer.clear()
        rig.arbiter.tick_once(now)
        return dict(self.node), dict(self.viewer)

    def fine_pairs(self) -> List[Tuple[int, int, int]]:
        """(universe, coarse, fine) of the 16 bit channels, for the check."""
        pairs = set()
        for lamp in self.rig.arbiter._fixture_maps.values():
            wire = self.rig.arbiter._wire_universe(lamp.universe)
            for coarse, fine in (
                    (lamp.pan_channels, lamp.pan_fine_channels),
                    (lamp.tilt_channels, lamp.tilt_fine_channels)):
                for one, other in zip(coarse, fine):
                    pair = [lamp.get_absolute_address(c)[1]
                            for c in (one, other)]
                    if wire is not None and max(pair) < 512:
                        pairs.add((wire, *pair))
        return sorted(pairs)

    def close(self) -> None:
        self.rig.close()


def scenes_of(config) -> Dict[str, Scene]:
    """Scenes for the Live tab and the pause: a colour, an aim, both."""
    groups = list(config.groups)
    aims = dict(zip(groups, itertools.cycle(
        ("preset:centre", "preset:cross", "mark:Mark", "preset:fanout"))))
    return {f"test/{scene.name}": scene for scene in (
        Scene("Amber", color="#FF8800", groups=groups[::2]),
        Scene("White", color="#FFFFFF", groups=groups),
        Scene("Aim", positions=aims),
        Scene("Both", color="#2040FF", groups=groups[1:], positions=aims))}


def auto_engine(config, energy: float):
    """Auto mode's engine after some seconds of the same music."""
    from audio.realtime_spectral import LiveFeatureFrame
    from auto.engine import AutoShowEngine
    engine = AutoShowEngine(config, {})
    for number in range(400):
        beat = (number % 43) / 43
        engine.on_feature_frame(LiveFeatureFrame(
            number / 86, energy * (1 - beat), 0.5, energy, 0.3, 0.4,
            energy * (1 - beat / 3), 0.5, 1500.0 + 3000 * energy))
    return engine


def load_engine(name: str):
    module, _, attribute = name.partition(":")
    return getattr(importlib.import_module(module), attribute)


# -- the cases ---------------------------------------------------------------

@dataclasses.dataclass
class Case:
    """``positions`` in the song, one for each frame. ``live``: number of the
    frame -> function(config) -> what changes on the Live tab before it.
    ``acts``: the same for everything else, function(engine, config).
    ``node``: compare what goes to the lamps too, not only to the 3D view."""
    build: Callable[[], Configuration]
    positions: List[Optional[float]]
    song: str = SONG
    live: Dict[int, Callable] = dataclasses.field(default_factory=dict)
    step: float = 1 / FPS
    acts: Dict[int, Callable] = dataclasses.field(default_factory=dict)
    node: bool = True


def _run(start: float, end: float, fps: float = FPS) -> List[float]:
    return [round(start + n / fps, 6)
            for n in range(int(round((end - start) * fps)))]


def _demo(name: str) -> Configuration:
    return Configuration.load(
        os.path.join(REPO_ROOT, "demos", "shows", f"{name}.lms"))


def _demo_positions(name: str) -> List[float]:
    """The whole song four times a second, and every frame around the
    places where a block starts or ends."""
    song = _demo(name).songs["Demo"]
    edges = set()
    for lane in song.timeline_data.lanes:
        for block in lane.light_blocks:
            for part in (block, *block.dimmer_blocks, *block.colour_blocks,
                         *block.movement_blocks, *block.special_blocks):
                edges.update((part.start_time, part.end_time))
    end = max(edges)
    frames = {n * FPS // 4 for n in range(int(end * 4) + 4)}
    for edge in edges:
        frames.update(int(edge * FPS) + n for n in (-1, 0, 1, 2))
    return [round(n / FPS, 6) for n in sorted(frames) if n >= 0]


def _one_effect(dimmer=None, movement=None) -> Configuration:
    """Three universes, all groups the same: a block that fades in, the next
    one crossfading over it, a pause, and a last one that is cut off."""
    config = build_large_rig(3)
    dimmer, movement = dimmer or {}, movement or {}
    variants = (
        (0.5, 4.5, {"ramp_in": 0.7},
         {"effect_speed": "1"}, {}),
        (3.5, 7.0, {"crossfade": True, "ramp_out": 0.5},
         {"effect_speed": "2", "direction": "up", "chase_scope": "global",
          "phase_offset_per_fixture": True, "spread_mirror": True},
         {"effect_speed": "2", "phase_offset_enabled": True,
          "phase_offset_degrees": 40.0}),
        (8.0, 9.7, {},
         {"effect_speed": "1/2", "direction": "in", "spread_blocks": 2,
          "intensity": 120.0},
         {"effect_speed": "1/2", "pan_amplitude": 80.0, "pan_max": 180.0}))
    lanes = []
    for number, group in enumerate(config.groups.values()):
        blocks = []
        for turn, (start, end, edge, light, motion) in enumerate(variants):
            block = LightBlock(start_time=start, end_time=end, effect_name="")
            when = {"start_time": start, "end_time": end, **edge}
            block.dimmer_blocks.append(
                DimmerBlock(**{**when, **light, **dimmer}))
            block.colour_blocks.append(ColourBlock(
                **when, red=255.0 - 60 * turn, green=90.0 * turn, blue=40.0))
            if any(f.type == "MH" for f in group.fixtures):
                when.pop("crossfade", None)
                fades = {k: v for k, v in when.items()
                         if k in MovementBlock.__dataclass_fields__}
                block.movement_blocks.append(MovementBlock(
                    **{**fades, **motion, **movement}))
            blocks.append(block)
        lanes.append(LightLane(
            name=group.name, fixture_targets=[group.name],
            light_blocks=blocks, lane_id=f"one-{number}"))
    config.songs[SONG] = Song(
        name=SONG, parts=[ShowPart("A", "#4477cc", "4/4", 120.0, 8, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    return config


def _all(value) -> Callable:
    return lambda config: dict.fromkeys(config.groups, value)


def _live(**values) -> Callable:
    """Values for the Live tab; a function gets the project."""
    return lambda config: {name: value(config) if callable(value) else value
                           for name, value in values.items()}


def _half(config) -> set:
    return set(list(config.groups)[::2])


def _with_song(universes: int = 3) -> Callable:
    return lambda: build_large_show(universes, bars=16)


def cases() -> Dict[str, Case]:
    """Every case by its name, the parts of the name divided by "/"."""
    found: Dict[str, Case] = {}
    for name in DEMOS:
        found[f"demo/{name}"] = Case(
            lambda name=name: _demo(name), _demo_positions(name), "Demo")
    for universes, mix in ((3, "mixed"), (2, "heads"), (2, "pixels"),
                           (2, "washes"), (20, "mixed")):
        found[f"large/{universes}-{mix}"] = Case(
            lambda u=universes, m=mix: build_large_show(u, m, bars=16),
            _run(3.5, 8.5 if universes > 3 else 12.5, 11)
            + _run(15.8, 16.3))
    alone = _run(0, 10, FPS / 2)
    for effect in DIMMER_REGISTRY:
        for spread in SPREADS if effect in TRAVELLING else SPREADS[:1]:
            found[f"dimmer/{effect}/{spread}"] = Case(
                lambda e=effect, s=spread: _one_effect(
                    dimmer={"effect_type": e, "spread": s}), alone)
    for effect in MOVEMENT_REGISTRY:
        for aim, target in (
                ("free", {}), ("floor", {"target_plane_name": "Floor"}),
                ("point", {"target_point": [2.0, -5.0, 1.5]})):
            found[f"movement/{effect}/{aim}"] = Case(
                lambda e=effect, t=target: _one_effect(
                    movement={"effect_type": e, **t}), alone)

    still: List[Optional[float]] = [None] * 100
    for look in LOOK_REGISTRY:
        found[f"look/{look}"] = Case(_with_song(), still, live={
            0: _live(looks=_all(look)),
            30: _live(colours=_all("red")),
            60: _live(colours=_all("red_cyan"))})
    from riffs.riff_library import RiffLibrary
    for riff in sorted(RiffLibrary().riffs):
        if riff.startswith("intensity/"):
            found[f"live-intensity/{riff.split('/')[1]}"] = Case(
                _with_song(), still, live={0: _live(
                    colours=_all("mag_amber"), intensities=_all(riff))})
    for shape in MOVEMENT_REGISTRY:
        if shape != "static":
            found[f"live-shape/{shape}"] = Case(_with_song(), still, live={
                0: _live(shapes=_all(shape)),
                40: _live(positions=_all("preset:centre")),
                70: _live(shape_stagger=50)})
    # Everything on top of a song, one thing after another.
    found["live/masters"] = Case(_with_song(), _run(3.5, 9.5, 22), live={
        10: _live(colours=_all("red_cyan")),
        20: _live(grandmaster=60),
        30: _live(submasters=lambda c: {
            g: 100 - 7 * n for n, g in enumerate(c.groups)}),
        40: _live(blackout=True),
        50: _live(flash=_half),
        60: _live(blackout=False),
        70: _live(flash=set(), strobe_on=True, strobe_rate=80),
        85: _live(strobe_on=False, colour_fx=_all("rainbow")),
        100: _live(dbo=True),
        110: _live(dbo=False, colours={}, colour_fx={}),
        120: _live(grandmaster=100)})
    found["live/all-at-once"] = Case(_with_song(), _run(3.5, 9.5, 22), live={
        0: _live(colours=_all("red_cyan"), looks=_all("wave"),
                 intensities=_all("intensity/Pulse"), shapes=_all("circle"),
                 grandmaster=80),
        70: _live(looks={}, shape_stagger=30)})
    found["live/20-universes"] = Case(_with_song(20), _run(7.5, 9.5, 11), live={
        0: _live(colours=_all("red_cyan"), looks=_all("wave"),
                 intensities=_all("intensity/Pulse"), shapes=_all("circle"))})
    # The song is stopped, started again, and jumps.
    found["transport/jumps"] = Case(
        _with_song(), _run(3.5, 4.5) + [None] * 10 + _run(4.5, 5)
        + _run(20, 20.5) + _run(7.9, 8.4) + _run(31.8, 32.4) + _run(0, 0.5))
    from scripts.frame_referee_cases import more_cases
    found.update(more_cases())
    return found


# -- record and check --------------------------------------------------------

def play(engine, case: Case, config) -> dict:
    """All frames of a case: {"node", "viewer": frame x universe x 512,
    and the universes of both}."""
    kept = ([], [])
    for number, position in enumerate(case.positions):
        engine.now = now = 1000.0 + number * case.step
        if number in case.acts:
            case.acts[number](engine, config)
        if number in case.live:
            engine.live(**case.live[number](config))
        for frames, frame in zip(kept, engine.frame(position, now)):
            frames.append(frame if case.node or frames is kept[1] else {})
        if hasattr(engine, "after"):
            engine.after()
    result = {}
    for name, frames in zip(("node", "viewer"), kept):
        universes = sorted(set().union(*frames))
        values = np.zeros((len(frames), len(universes), 512), np.uint8)
        for number, frame in enumerate(frames):
            for place, universe in enumerate(universes):
                if universe in frame:
                    values[number, place] = np.frombuffer(
                        frame[universe], np.uint8)
        result[name] = values
        result[f"{name}_universes"] = np.array(universes, dtype=int)
    return result


def _play_case(engine_name: str, case: Case):
    config = case.build()
    engine = load_engine(engine_name)(config, case.song)
    try:
        return play(engine, case, config), engine, config
    finally:
        engine.close()


def path_of(folder: str, name: str) -> str:
    return os.path.join(folder, name.replace("/", "__") + ".npz")


def record_case(folder: str, name: str) -> dict:
    case = cases()[name]
    frames, engine, _config = _play_case(TODAY, case)
    path = path_of(folder, name)
    np.savez_compressed(
        path + ".tmp.npz", pairs=np.array(engine.fine_pairs(), dtype=int
                                          ).reshape(-1, 3),
        positions=np.array([np.nan if p is None else p
                            for p in case.positions]), **frames)
    os.replace(path + ".tmp.npz", path)
    return {"case": name, "frames": len(case.positions),
            "lit": bool(frames["viewer"].any()),
            "moves": bool((frames["viewer"] != frames["viewer"][:1]).any())}


def off_by(expected, found, pairs, universes, tolerance: int):
    """How far each channel is off, 0 where it is close enough. The two
    halves of a 16 bit channel count as one number."""
    off = np.abs(expected.astype(np.int32) - found.astype(np.int32))
    off[off <= tolerance] = 0
    place = {int(u): n for n, u in enumerate(universes)}
    for universe, coarse, fine in pairs:
        if int(universe) not in place:
            continue
        at = place[int(universe)]
        both = [256 * f[:, at, coarse].astype(np.int32) + f[:, at, fine]
                for f in (expected, found)]
        wrong = np.abs(both[0] - both[1])
        wrong[wrong <= tolerance] = 0
        # Said in steps of the coarse channel, one at least.
        off[:, at, coarse] = -(-wrong // 256)
        off[:, at, fine] = 0
    return off


def compare(reference, frames, tolerance: int) -> dict:
    """The verdict of one case, with the first wrong channel."""
    exact = True
    for name in ("node", "viewer"):
        universes = reference[f"{name}_universes"]
        if list(universes) != list(frames[f"{name}_universes"]):
            return {"correct": False, "exact": False, "first":
                    f"{name}: universes {list(map(int, universes))} expected,"
                    f" {list(map(int, frames[f'{name}_universes']))} found"}
        expected, found = reference[name], frames[name]
        if expected.shape != found.shape:
            return {"correct": False, "exact": False, "first":
                    f"{name}: {len(expected)} frames expected, "
                    f"{len(found)} found (record again?)"}
        exact = exact and bool((expected == found).all())
        off = off_by(expected, found, reference["pairs"], universes, tolerance)
        if off.any():
            frame, place, channel = map(int, np.argwhere(off)[0])
            position = float(reference["positions"][frame])
            return {
                "correct": False, "exact": False,
                "frames": int(off.any(axis=(1, 2)).sum()),
                "channels": int(off.any(axis=0).sum()),
                "largest": int(off.max()),
                "where": {"to": name, "frame": frame,
                          "position": None if position != position
                          else position,
                          "universe": int(universes[place]),
                          "channel": channel + 1},
                "first": f"{name}: frame {frame}"
                         + (f" at {position:.3f} s" if position == position
                            else "")
                         + f", universe {int(universes[place])}, channel "
                           f"{channel + 1}: {expected[frame, place, channel]}"
                           f" expected, {found[frame, place, channel]} found"}
    return {"correct": True, "exact": exact}


def _lamp(config, where: dict) -> str:
    """The lamp and what the channel does. ``where`` counts universes as on
    the wire."""
    from utils.artnet.arbiter import universe_mapping_from_config
    mapping = universe_mapping_from_config(config)
    for fixture in config.fixtures:
        mode = next((m for m in fixture.available_modes
                     if m.name == fixture.current_mode), None)
        number = where["channel"] - fixture.address
        if mode and mapping.get(fixture.universe) == where["universe"] \
                and 0 <= number < mode.channels:
            return f"{fixture.name} ({fixture.model.strip()}), its " \
                   f"channel {number + 1}"
    return "no lamp there"


def check_case(folder: str, name: str, engine: str, tolerance: int) -> dict:
    path = path_of(folder, name)
    if not os.path.exists(path):
        return {"case": name, "correct": False, "exact": False,
                "first": "no reference (record again?)"}
    try:
        frames, _engine, config = _play_case(engine, cases()[name])
    except Exception as error:
        return {"case": name, "correct": False, "exact": False,
                "first": f"{type(error).__name__}: {error}"}
    with np.load(path) as reference:
        verdict = compare(reference, frames, tolerance)
    if "where" in verdict:
        verdict["first"] += f" - {_lamp(config, verdict['where'])}"
    return {"case": name, **verdict}


def chosen(patterns) -> List[str]:
    names = [n for n in cases() if not patterns
             or any(fnmatch.fnmatch(n, p) for p in patterns)]
    if not names:
        raise SystemExit(f"no case like {' '.join(patterns)}")
    return names


def in_parallel(command: str, names, jobs: int, *arguments):
    """The results of ``record_case`` or ``check_case`` for all, as they
    come. Plain processes that print lines: a process pool needs semaphores
    in shared memory, and a cluster may delete those when somebody logs out."""
    if jobs <= 1:
        yield from (CASE_COMMANDS[command](name, *arguments)
                    for name in names)
        return
    lines: queue.Queue = queue.Queue()
    workers = []

    def follow(worker):
        for line in worker.stdout:
            if line.startswith("{"):
                lines.put(json.loads(line))
        lines.put(worker.wait())

    for number in range(min(jobs, len(names))):
        workers.append(subprocess.Popen(
            [sys.executable, "-W", "ignore", os.path.abspath(__file__),
             "_case", command, json.dumps([names[number::jobs], arguments])],
            cwd=REPO_ROOT, stdout=subprocess.PIPE, text=True,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}))
        threading.Thread(target=follow, args=(workers[-1],),
                         daemon=True).start()
    running = len(workers)
    while running:
        line = lines.get()
        if isinstance(line, dict):
            yield line
        else:
            running -= 1
            if line:
                raise SystemExit(f"a worker failed ({line}), see above")


CASE_COMMANDS = {
    "record": lambda name, folder: record_case(folder, name),
    "check": lambda name, folder, engine, tolerance: check_case(
        folder, name, engine, tolerance)}


def record(folder: str, patterns=(), jobs: int = 1) -> List[dict]:
    os.makedirs(folder, exist_ok=True)
    results = list(in_parallel("record", chosen(patterns), jobs,
                               os.path.abspath(folder)))
    with open(os.path.join(folder, "about.json"), "w") as file:
        json.dump({"commit": commit(), "changed": changed()}, file)
    return results


def check(folder: str, engine: str = TODAY, patterns=(), tolerance: int = 1,
          jobs: int = 1, tell=lambda verdict: None) -> dict:
    verdicts = []
    for verdict in in_parallel("check", chosen(patterns), jobs,
                               os.path.abspath(folder), engine, tolerance):
        verdicts.append(verdict)
        tell(verdict)
    wrong = sorted((v for v in verdicts if not v["correct"]),
                   key=lambda v: v["case"])
    return {"cases": len(verdicts), "wrong": len(wrong),
            "exact": sum(v["exact"] for v in verdicts),
            "correct": not wrong, "first": wrong[0] if wrong else None}


# -- how long it takes -------------------------------------------------------

#: What is measured: (the song plays, what is on on the Live tab).
SCENES = {
    "timeline": (True, {}),
    "effects-stagger": (False, {
        "colours": _all("red_cyan"), "intensities": _all("intensity/Pulse"),
        "shapes": _all("circle"), "shape_stagger": 50}),
    "all": (True, {
        "colours": _all("red_cyan"), "looks": _all("wave"),
        "intensities": _all("intensity/Pulse"), "shapes": _all("circle"),
        "grandmaster": 80}),
}


def time_once(engine_name: str, universes: int, mix: str, scene: str,
              frames: int = 110) -> dict:
    """Milliseconds of each frame over five seconds of a busy song."""
    config = build_large_show(universes, mix, bars=16)
    start = time.perf_counter()
    engine = load_engine(engine_name)(config, SONG)
    built = time.perf_counter() - start
    playing, live = SCENES[scene]
    engine.live(**_live(**live)(config))
    wall, cpu = [], []
    for number in range(frames + 1):
        moment = number * 5.0 / frames
        begun, worked = time.perf_counter(), time.thread_time()
        engine.frame(3.5 + moment if playing else None, 1000.0 + moment)
        if number:      # the first one builds what is kept
            cpu.append(1000 * (time.thread_time() - worked))
            wall.append(1000 * (time.perf_counter() - begun))
        if hasattr(engine, "after"):    # not part of the frame
            engine.after()
    engine.close()
    return {"wall": wall, "cpu": cpu, "built": built}


def _time_apart(root: str, *arguments) -> dict:
    """``time_once`` in a process of its own, with the code in ``root``."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore",
         os.path.join(root, "scripts", "frame_referee.py"), "_time",
         *map(str, arguments)], cwd=root, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    if done.returncode:
        raise SystemExit(f"the measurement in {root} failed")
    return json.loads(done.stdout.splitlines()[-1])


def growth(sizes, times) -> dict:
    """How the time grows with the size: ``power`` 1 is in proportion, 2 is
    four times the time for twice the size. From all sizes above the
    smallest third, where fixed costs no longer hide it; ``last`` is the
    power between the two largest, which shows a bend."""
    size, ms = np.log(np.array(sizes, float)), np.log(np.array(times, float))
    start = min(len(sizes) // 3, len(sizes) - 2)
    power, offset = np.polyfit(size[start:], ms[start:], 1)
    last = (ms[-1] - ms[-2]) / (size[-1] - size[-2])
    return {"power": round(float(power), 2), "last": round(float(last), 2),
            "factor": float(np.exp(offset))}


def expected_at(size: float, sizes, times) -> Tuple[float, float]:
    """Milliseconds at ``size``, from the last two sizes and from all: the
    two ends of a guess."""
    grown = growth(sizes, times)
    guesses = (times[-1] * (size / sizes[-1]) ** grown["last"],
               grown["factor"] * size ** grown["power"])
    return min(guesses), max(guesses)


def scale(engine: str, root: str, sizes, mix: str, scenes, rounds: int,
          frames: int, goal: int, tell=print) -> dict:
    """The work of the thread (cpu) for each size, one process each."""
    found = {}
    for scene in scenes:
        done, middles = [], []
        for size in sizes:
            try:
                result = middle_of([
                    _time_apart(root, engine, size, mix, scene, frames)
                    for _round in range(rounds)])
            except SystemExit as error:
                tell(f"{scene:>16} {size:4} universes: {error}")
                break
            done.append(size)
            middles.append(result["cpu"])
            tell(f"{scene:>16} {size:4} universes  median "
                 f"{result['cpu']['median']:9.2f}  99th "
                 f"{result['cpu']['p99']:9.2f}  worst "
                 f"{result['cpu']['worst']:9.2f} ms   ready after "
                 f"{result['built']:.1f} s")
        found[scene] = {"sizes": done, "cpu": middles}
        if len(done) >= 3:
            for name in ("median", "p99"):
                times = [max(m[name], 1e-3) for m in middles]
                grown = growth(done, times)
                line = (f"{scene:>16} {name}: grows with the power "
                        f"{grown['power']:.2f}, at the end {grown['last']:.2f}")
                if done[-1] < goal:
                    low, high = expected_at(goal, done, times)
                    line += (f"; a guess for {goal} universes: "
                             f"{low:.0f} to {high:.0f} ms")
                found[scene][name] = grown
                tell(line)
    return found


def middle_of(runs: List[dict]) -> dict:
    """Median and 99th percentile of each run, then the middle run: one
    disturbed run does not count."""
    result = {}
    for clock in ("wall", "cpu"):
        numbers = np.array([[*np.percentile(run[clock], (50, 99)),
                             max(run[clock])] for run in runs])
        result[clock] = dict(zip(
            ("median", "p99", "worst"),
            (round(float(n), 2) for n in np.median(numbers, axis=0))))
    result["built"] = round(float(np.median([r["built"] for r in runs])), 2)
    return result


def measure(engine: str, against: str, universes: int, mix: str, scenes,
            rounds: int, tell=lambda line: None) -> dict:
    """Both in turns, so that whatever else the computer does hits both.
    ``against``: the folder of the checkout to compare with."""
    results = {}
    for scene in scenes:
        runs = {"before": [], "now": []}
        for _turn in range(rounds):
            runs["before"].append(
                _time_apart(against, TODAY, universes, mix, scene))
            runs["now"].append(
                _time_apart(REPO_ROOT, engine, universes, mix, scene))
        before, now = middle_of(runs["before"]), middle_of(runs["now"])
        results[scene] = {
            "before": before, "now": now,
            "times faster": round(before["cpu"]["median"]
                                  / max(now["cpu"]["median"], 1e-3), 2)}
        tell(line_of(scene, results[scene]))
    return results


def line_of(scene: str, result: dict) -> str:
    before, now = result["before"], result["now"]
    return (f"{scene:>16}  before {before['wall']['median']:7.2f}"
            f" /{before['wall']['p99']:7.2f}   now {now['wall']['median']:7.2f}"
            f" /{now['wall']['p99']:7.2f} ms   cpu {before['cpu']['median']:.2f}"
            f" -> {now['cpu']['median']:.2f}   {result['times faster']:.1f}x"
            f"   ready after {now['built']:.1f} s")


# -- the results list --------------------------------------------------------

def _git(*arguments) -> str:
    return subprocess.run(["git", "-C", REPO_ROOT, *arguments],
                          capture_output=True, text=True).stdout.strip()


def commit() -> str:
    return _git("rev-parse", "--short", "HEAD")


def changed() -> bool:
    return bool(_git("status", "--porcelain", "--untracked-files=no"))


def add_to_board(path: str, line: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    # One write in append mode: several workspaces may add at once.
    with open(path, "a") as file:
        file.write(json.dumps(line) + "\n")


def board_lines(path: str) -> List[str]:
    """Correct ones first, the fastest on top."""
    if not os.path.exists(path):
        return ["nothing there yet"]
    with open(path) as file:
        entries = [json.loads(line) for line in file if line.strip()]

    def slowest(entry):
        return max((r["now"]["cpu"]["p99"]
                    for r in (entry.get("times") or {}).values()),
                   default=float("inf"))
    lines = []
    for entry in sorted(entries, key=lambda e: (not e["check"]["correct"],
                                                slowest(e))):
        verdict = entry["check"]
        head = (f"{entry['name']:<24} {entry['commit']}"
                f"{'+' if entry['changed'] else ' '} {entry['date']}  ")
        if not verdict["correct"]:
            lines.append(head + f"WRONG in {verdict['wrong']} of "
                                f"{verdict['cases']} cases")
            continue
        lines.append(head + f"{entry['universes']} universes {entry['mix']}  "
                     + "  ".join(
                         f"{scene} {r['now']['cpu']['median']:.1f}"
                         f"/{r['now']['cpu']['p99']:.1f} ms"
                         f" {r['times faster']:.1f}x"
                         for scene, r in entry["times"].items())
                     + f"  load {entry['load']}")
    return lines


# -- the command line --------------------------------------------------------

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_time"]:
        print(json.dumps(time_once(
            argv[1], int(argv[2]), argv[3], argv[4],
            *map(int, argv[5:6]))))
        return 0
    if argv[:1] == ["_case"]:
        names, arguments = json.loads(argv[2])
        for name in names:
            print(json.dumps(CASE_COMMANDS[argv[1]](name, *arguments)),
                  flush=True)
        return 0
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=(
        "record", "check", "time", "score", "board", "cases", "scale"))
    parser.add_argument("folder", nargs="?", help="where the reference is")
    parser.add_argument("--engine", default=TODAY, help="module:Class")
    parser.add_argument("--cases", nargs="+", default=[], metavar="PATTERN",
                        help='only these, such as "dimmer/*"')
    parser.add_argument("--tolerance", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--against", default=REPO_ROOT, metavar="PATH",
                        help="time: compare with the code in this checkout; "
                             "scale: measure that one")
    parser.add_argument("--universes", type=int, default=20)
    parser.add_argument("--sizes", type=int, nargs="+",
                        default=[1, 2, 5, 10, 20, 40, 80], help="scale")
    parser.add_argument("--goal", type=int, default=400, help="scale")
    parser.add_argument("--frames", type=int, default=110, help="scale")
    parser.add_argument("--mix", default="mixed")
    parser.add_argument("--scenes", nargs="+", default=list(SCENES),
                        choices=list(SCENES))
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--name", help="score: what the list calls it")
    parser.add_argument("--board", default=BOARD)
    args = parser.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if args.what == "cases":
        print("\n".join(chosen(args.cases)))
        return 0
    if args.what == "board":
        print("\n".join(board_lines(args.board)))
        return 0
    if args.what == "scale":
        found = scale(args.engine, os.path.abspath(args.against), args.sizes,
                      args.mix, args.scenes, args.rounds, args.frames,
                      args.goal, lambda line: print(line, flush=True))
        print(json.dumps(found))
        return 0
    if args.what != "time" and not args.folder:
        parser.error("which folder?")

    if args.what == "record":
        results = record(args.folder, args.cases, args.jobs)
        for result in results:
            if not (result["lit"] and result["moves"]):
                print(f"{result['case']}: "
                      + ("never changes" if result["lit"] else "stays dark"))
        print(f"{len(results)} cases, "
              f"{sum(r['frames'] for r in results)} frames recorded")
        return 0

    verdict = None
    if args.what in ("check", "score"):
        verdict = check(
            args.folder, args.engine, args.cases, args.tolerance, args.jobs,
            lambda v: None if v["correct"] else print(
                f"WRONG {v['case']}: {v['first']}", flush=True))
        print(f"{verdict['cases']} cases, {verdict['wrong']} wrong, "
              f"{verdict['exact']} the same to the last bit")
        if args.what == "check":
            return 0 if verdict["correct"] else 1

    from scripts.benchmark_universes import load
    busy, times = load(), None
    if verdict is None or verdict["correct"]:
        print(f"{args.universes} universes, {args.mix}, load {busy}: "
              "median / 99th percentile")
        times = measure(args.engine, os.path.abspath(args.against),
                        args.universes, args.mix, args.scenes, args.rounds,
                        lambda line: print(line, flush=True))
    if args.what == "score":
        add_to_board(args.board, {
            "name": args.name or args.engine.rpartition(":")[2],
            "engine": args.engine, "commit": commit(), "changed": changed(),
            "date": time.strftime("%Y-%m-%d %H:%M"), "load": busy,
            "universes": args.universes, "mix": args.mix,
            "tolerance": args.tolerance, "check": verdict, "times": times})
        return 0 if verdict["correct"] else 1
    return 0


if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":
        # Auto mode walks over sets: the same order in every process.
        os.execve(sys.executable, [sys.executable, *sys.argv],
                  {**os.environ, "PYTHONHASHSEED": "0"})
    # The classes a variant imports from here must be the same ones.
    from scripts.frame_referee import main as run
    sys.exit(run())
