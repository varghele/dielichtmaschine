"""More cases for scripts/frame_referee.py: what came with v1.6b, what a
faster calculation is likely to forget (docs/profiling-plan.md, "Order"),
and edits while the song plays."""
from __future__ import annotations

import base64
import io
import os
from typing import Dict

import numpy as np
from PIL import Image

from config.models import (
    ColourBlock, Configuration, DimmerBlock, FixtureGroup, LightBlock,
    LightLane, MovementBlock, PauseLook, SavedLook, ShowPart, Song,
    SpecialBlock, Spot, TimelineData,
)
from demos.generate_large_rig import (
    SONG, build_large_rig, build_large_show)
from effects.looks import LOOK_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.spread import SPREADS
from scripts.frame_referee import (
    FPS, REPO_ROOT, Case, _all, _live, _one_effect, _run, _with_song)

ALONE = _run(0, 10, FPS / 2)


def small_picture() -> str:
    """A picture as a project stores it."""
    x, y = np.meshgrid(np.arange(40), np.arange(12))
    rgb = np.stack([6 * x, 20 * y, (x * y) % 256], axis=2).astype(np.uint8)
    file = io.BytesIO()
    Image.fromarray(rgb).save(file, "PNG")
    return base64.b64encode(file.getvalue()).decode("ascii")


#: What a colour block or a saved look with content has.
CONTENT = {
    "text": {"look": "text", "look_text": "Die Lichtmaschine"},
    "picture": {"look": "picture", "look_picture": small_picture()},
    "picture-drift": {"look": "picture", "look_picture": small_picture(),
                      "look_drift": True, "look_fit": True}}
LOOKS = {**{name: {"look": name} for name in LOOK_REGISTRY}, **CONTENT}


def song(config: Configuration, lanes, parts=None) -> Configuration:
    """``lanes``: [(targets, one block with its sublanes)]."""
    config.songs[SONG] = Song(
        name=SONG, parts=parts or [
            ShowPart("A", "#4477cc", "4/4", 120.0, 16, "instant")],
        timeline_data=TimelineData(lanes=[
            LightLane(name=f"L{n}", fixture_targets=list(targets),
                      light_blocks=[block], lane_id=f"more-{n}")
            for n, (targets, block) in enumerate(lanes)]))
    return config


def _look_song(look: dict, two=None, dimmer="pulse", apart=False,
               **colour) -> Configuration:
    """The look fades in, crossfades into the same one at another speed,
    fades out over a plain colour, and starts once more with a cut.
    ``dimmer`` None: no dimmer block. ``apart``: the dimmers are on lanes of
    their own."""
    config = build_large_rig(3)
    first = {"red": 255.0, "green": 60.0, "blue": 10.0, **colour}
    lanes = []
    for number, name in enumerate(config.groups):
        block = LightBlock(start_time=0, end_time=10, effect_name="")
        block.colour_blocks = [
            ColourBlock(0.5, 4.0, ramp_in=0.8, second_color=two,
                        **look, **first),
            ColourBlock(3.0, 7.0, crossfade=True, ramp_out=0.7,
                        effect_speed="2", second_color=two,
                        **{**look, **first, "white": 90.0}),
            ColourBlock(5.8, 7.5, green=200.0, blue=80.0),
            ColourBlock(8.0, 9.7, effect_speed="1/2", second_color=two,
                        color_mode="Wheel", color_wheel_position=111,
                        **look, **first)]
        light = LightBlock(start_time=0, end_time=10, effect_name="") \
            if apart else block
        if dimmer:
            light.dimmer_blocks = [
                DimmerBlock(0.2, 3.6, intensity=230.0, effect_type=dimmer,
                            ramp_in=0.5, spread=SPREADS[number % 5]),
                DimmerBlock(3.2, 9.0, intensity=140.5, crossfade=True,
                            effect_type="chase", effect_speed="2"),
                DimmerBlock(9.0, 9.9, effect_type="sparkle")]
        if apart:
            lanes.append(([name], light))
        lanes.append(([name], block))
    lanes[-1][0].append(list(config.groups)[0])     # one lane over two groups
    return song(config, lanes)


def _directions(shape, **direction) -> Configuration:
    config = _one_effect(movement={
        "effect_type": shape, "phase_offset_enabled": True,
        "phase_offset_degrees": 35.0, **direction})
    heads = [g for g in config.groups.values()
             if any(f.type == "MH" for f in g.fixtures)]
    for number, fixture in enumerate(f for g in heads for f in g.fixtures):
        fixture.z -= 1.5 * (number % 2)         # two rows
    return config


def _saved_looks() -> Configuration:
    config = build_large_show(3, bars=16)
    for name, content in CONTENT.items():
        config.look_pool[name] = SavedLook(
            effect_speed="2" if name == "text" else "1/2", **content)
    return config


def _many_groups() -> Configuration:
    """A group for every lamp or two, so more than 64 of them."""
    config = build_large_rig(3)
    fixtures = [f for g in config.groups.values() for f in g.fixtures]
    config.groups.clear()
    for number, fixture in enumerate(fixtures):
        fixture.groups = [f"G{number:02d}"]
        members = [fixture] if number % 9 else [fixture, *fixtures[
            number + 1:number + 2]]
        config.groups[f"G{number:02d}"] = FixtureGroup(
            f"G{number:02d}", members)
    lanes = []
    for number, name in enumerate(config.groups):
        shift = number % 7 / 10
        lanes.append(([name], LightBlock(
            start_time=0, end_time=10, effect_name="",
            dimmer_blocks=[DimmerBlock(
                shift, 6 + shift, spread=SPREADS[number % 5], ramp_out=1.0,
                effect_type=("wave", "chase", "sparkle")[number % 3])],
            colour_blocks=[ColourBlock(
                shift, 7 + shift, red=200.0, white=30.0, ramp_in=0.5,
                look=("", "wave", "roll")[number % 3])],
            movement_blocks=[MovementBlock(
                shift, 5 + shift, effect_type="circle")])))
    return song(config, lanes)


def _unknown_lamps() -> Configuration:
    """Lamps without a definition: a whole group, and one among others."""
    config = build_large_show(3, bars=16)
    groups = list(config.groups.values())
    for fixture in [*groups[1].fixtures, groups[0].fixtures[2],
                    groups[5].fixtures[0]]:
        fixture.model = "Not in the library"
    return config


def _two_on_one_address() -> Configuration:
    config = build_large_show(3, bars=16)
    for group in config.groups.values():
        if group.fixtures[0].type == "MH":
            first, second = group.fixtures[:2]
            second.universe, second.address = first.universe, first.address
    return config


def _marked(config: Configuration) -> Configuration:
    config.spots["Mark"] = Spot("Mark", 1.0, -2.0, 1.0)
    return config


def _gliding() -> Configuration:
    """Movements of all kinds while the tempo glides from 90 to 140."""
    config = _marked(build_large_rig(3))
    heads = [name for name, g in config.groups.items()
             if any(f.type == "MH" for f in g.fixtures)]
    lanes = []
    for number, name in enumerate(heads):
        for turn, shape in enumerate(MOVEMENT_REGISTRY):
            start = 1.9 * turn + number / 3
            lanes.append(([name], LightBlock(
                start_time=start, end_time=start + 4, effect_name="",
                dimmer_blocks=[DimmerBlock(start, start + 4)],
                movement_blocks=[MovementBlock(
                    start, start + 2.6, effect_type=shape, crossfade=True,
                    effect_speed=("1", "4")[turn % 2],
                    phase_offset_enabled=True, phase_offset_degrees=50.0,
                    target_plane_name=("Floor", None, None)[turn % 3],
                    target_spot_name=(None, "Mark", None)[turn % 3])])))
    return song(config, lanes, [
        ShowPart("A", "#4477cc", "4/4", 90.0, 2, "instant"),
        ShowPart("B", "#4477cc", "4/4", 140.0, 8, "gradual"),
        ShowPart("C", "#4477cc", "4/4", 70.0, 4, "gradual")])


# -- edits while the song plays ----------------------------------------------

def _first_lane(config):
    return config.songs[SONG].timeline_data.lanes[0]


def _edit_blocks(engine, config) -> None:
    lane = _first_lane(config)
    block = lane.light_blocks[1]
    block.dimmer_blocks[0].effect_type = "strobe"
    block.movement_blocks[0].start_time += 0.4
    block.movement_blocks[0].target_plane_name = None
    block.movement_blocks[0].target_point = [3.0, -2.0, 1.0]
    block.colour_blocks[0].look = "wave"
    block.special_blocks.append(SpecialBlock(
        block.start_time, block.end_time, gobo_index=5, zoom=11.0))
    engine.edited("blocks", lane)


def _edit_targets(engine, config) -> None:
    lane = _first_lane(config)
    lane.fixture_targets = list(config.groups)[3:7]
    engine.edited("targets", lane)


def _edit_lanes(engine, config) -> None:
    lanes = config.songs[SONG].timeline_data.lanes
    lanes[2].muted = True
    lanes.insert(4, lanes.pop())        # above the others no more
    del lanes[6]
    engine.edited("lanes")


def _edit_tempo(engine, config) -> None:
    for part in config.songs[SONG].parts:
        part.bpm = 97.0
    engine.edited("tempo")


def _edit_stage(engine, config) -> None:
    config.spots["Mark"].x += 3.0
    for fixture in list(config.groups.values())[0].fixtures:
        fixture.z -= 2.0
        fixture.x *= -0.5
    engine.edited("stage")


def _edit_rig(engine, config) -> None:
    groups = list(config.groups.values())
    first, second = groups[0].fixtures[:2]
    first.address, second.address = second.address, first.address
    groups[1].fixtures.append(groups[2].fixtures.pop())
    engine.edited("rig")


def _with_marks() -> Configuration:
    config = _marked(build_large_show(3, bars=16))
    for lane in config.songs[SONG].timeline_data.lanes[:3]:
        for block in lane.light_blocks:
            for movement in block.movement_blocks:
                movement.target_plane_name = None
                movement.target_spot_name = "Mark"
    return config


# -- all of them -------------------------------------------------------------

def more_cases() -> Dict[str, Case]:
    found: Dict[str, Case] = {}
    path = os.path.join(REPO_ROOT, "tests", "fixtures", "ramps_crossfade.lms")
    fades = Configuration.load(path)
    name = next(iter(fades.songs))
    end = max(b.end_time for lane in fades.songs[name].timeline_data.lanes
              for b in lane.light_blocks)
    found["fixture/ramps_crossfade"] = Case(
        lambda: Configuration.load(path), _run(0, end + 0.5), name)

    for shape in MOVEMENT_REGISTRY:
        found[f"crossfade/{shape}"] = Case(
            lambda s=shape: _crossfading(s), ALONE)
    found["crossfade/gliding-tempo"] = Case(_gliding, _run(0, 26, 22))

    for look, content in LOOKS.items():
        for two in (None, [0.0, 80.0, 255.0]):
            found[f"look-block/{look}/{'two' if two else 'one'}"] = Case(
                lambda c=content, t=two: _look_song(c, t), ALONE)
    for title, options in (
            ("no-dimmer", {"dimmer": None}), ("other-lane", {"apart": True}),
            ("static", {"dimmer": "static"}),
            ("sparkle", {"dimmer": "sparkle"}),
            ("emitters", {"white": 120.0, "amber": 200.0, "uv": 50.0})):
        for look in ("wave", "picture-drift"):
            found[f"look-block/{look}/{title}"] = Case(
                lambda look=look, o=options: _look_song(
                    LOOKS[look], [255.0, 255.0, 255.0], **o), ALONE)

    for shape in MOVEMENT_REGISTRY:
        for spread in SPREADS[1:]:
            for mirror in (False, True):
                if shape == "static" or shape not in ("circle", "fan") \
                        and (mirror or spread != "column"):
                    continue
                found[f"direction/{shape}/{spread}"
                      + ("-mirror" if mirror else "")] = Case(
                    lambda s=shape, sp=spread, m=mirror: _directions(
                        s, spread=sp, spread_mirror=m), ALONE)
    found["direction/circle/blocks"] = Case(lambda: _directions(
        "circle", spread="column", spread_blocks=3), ALONE)

    still = [None] * 100
    for name in CONTENT:
        found[f"pool/{name}"] = Case(_saved_looks, still, live={
            0: _live(looks=_all(f"pool:{name}")),
            25: _live(colours=_all("red_cyan")),
            50: _live(intensities=_all("intensity/Pulse"),
                      submasters=_all(70)),
            75: _live(colour_fx=_all("rainbow"), flash=lambda c: set(
                list(c.groups)[::3]))})

    found["rig/two-on-one-address"] = Case(     # today's yoke pass is wrong
        _two_on_one_address, _run(3.5, 9.5, 11), node=False)
    found["rig/no-definition"] = Case(
        _unknown_lamps, _run(3.5, 9.5, 11), live={
            20: _live(colours=_all("red_cyan"), shapes=_all("circle")),
            40: _live(looks=_all("wave"), flash=lambda c: set(c.groups))})
    found["rig/many-groups"] = Case(_many_groups, _run(0, 9, 11), live={
        50: _live(looks=_all("ripple"), intensities=_all("intensity/Pulse")),
        70: _live(looks={}, shapes=_all("circle"))})

    found["live/scenes"] = Case(
        lambda: _marked(build_large_show(3, bars=16)), _run(3.5, 9, 22),
        live={
            0: _live(scene="test/Amber"), 15: _live(scene="test/White"),
            30: _live(scene="test/Aim"),
            45: _live(scene="test/Both", submasters=_all(60)),
            60: _live(colours=_all("mag_amber")),
            70: _live(colours={}, positions=_all("preset:centre")),
            80: _live(looks=_all("wave")),
            95: _live(shapes=_all("figure_8"), positions={}),
            110: _live(scene=None)})

    def look(**values):
        return lambda engine, _config: engine.pause_look(
            PauseLook(**values) if values else None)
    found["pause/looks"] = Case(
        lambda: _marked(build_large_show(3, bars=16)),
        [None] * 80 + _run(3.5, 4) + [None] * 10, acts={
            0: look(mode="warm_white", level=35),
            15: look(mode="blackout"), 25: look(mode="scene",
                                                scene="test/Amber"),
            35: look(mode="scene", scene="test/Both", level=50),
            45: look(mode="hold_last"), 50: look(mode="scene",
                                                 scene="test/Aim"),
            110: look()}, live={
                60: _live(grandmaster=50, colours=lambda c: {
                    next(iter(c.groups)): "red"})})

    def item(state, **more):
        return lambda engine, _config: engine.preflight(state, **more)
    acts = {}
    for number, (action, more) in enumerate((
            ("flash_full", {}), ("rgb_steps", {"rgb": 1}),
            ("special_steps", {"special": 3}), ("aim_spot", {}),
            ("hold_aim_for_capture", {"focus": 40, "zoom": 200}))):
        for turn in range(3):
            acts[3 * (3 * number + turn)] = (
                lambda engine, config, a=action, t=turn, m=more:
                engine.preflight({"action": a, "spot": "Mark", "group": list(
                    config.groups)[(0, 6, 9)[t] % len(config.groups)]}, **m))
    acts[46] = item(None)
    found["preflight/items"] = Case(
        lambda: _marked(build_large_rig(6)) and _marked(
            build_large_show(6, bars=16)), [None] * 50, acts=acts)

    def auto(energy):
        return lambda engine, _config: engine.auto(energy)
    found["auto/quiet"] = Case(_with_song(), [None] * 260, step=1 / 22,
                               acts={2: auto(0.2), 250: auto(None)})
    found["auto/loud"] = Case(
        _with_song(), [None] * 420, step=1 / 22, acts={
            2: auto(0.9),
            200: lambda engine, _config: engine.speed_limit(60.0)},
        live={300: _live(looks=_all("wave"), shapes=_all("circle")),
              340: _live(looks={}, shapes={})})
    found["speed/limit"] = Case(_with_song(), _run(3.5, 9.5, 22), acts={
        0: lambda engine, _config: engine.speed_limit(90.0),
        70: lambda engine, _config: engine.speed_limit(20.0),
        110: lambda engine, _config: engine.speed_limit(0.0)})

    def hold(on):
        return lambda engine, _config: engine.hold(on)
    found["hold/paused"] = Case(
        _with_song(), _run(4, 5) + [5.0] * 20 + _run(7.8, 8.5), acts={
            44: hold(True), 64: hold(False)}, live={
                50: _live(colours=lambda c: {next(iter(c.groups)): "red"})})

    for title, build, change in (
            ("blocks", _with_song(), _edit_blocks),
            ("targets", _with_song(), _edit_targets),
            ("lanes", _with_song(), _edit_lanes),
            ("tempo", _with_song(), _edit_tempo),
            ("stage", _with_marks, _edit_stage),
            ("rig", _with_song(), _edit_rig)):
        found[f"edit/{title}"] = Case(build, _run(8.5, 11.5, 22), acts={
            20: change}, live={0: _live(shapes=lambda c: dict.fromkeys(
                list(c.groups)[4:], "circle"), looks=lambda c: dict.fromkeys(
                    list(c.groups)[-2:], "wave"))})
    found["edit/rig-while-paused"] = Case(
        _with_song(), [9.0] * 20, acts={
            4: hold(True), 10: _edit_rig})
    return found


def _crossfading(shape: str) -> Configuration:
    """Three movements over each other in every lane of heads, the shape in
    between, each with another way to aim."""
    config = _marked(_one_effect(movement={"effect_type": shape}))
    for lane in config.songs[SONG].timeline_data.lanes:
        for block, aim in zip(lane.light_blocks, (
                {"target_plane_name": "Floor"}, {"target_spot_name": "Mark"},
                {"target_point": [-3.0, 4.0, 0.5]})):
            for movement in block.movement_blocks:
                movement.crossfade = True
                for name, value in aim.items():
                    setattr(movement, name, value)
        if any(b.movement_blocks for b in lane.light_blocks):
            lane.light_blocks[1].movement_blocks.append(MovementBlock(
                6.0, 9.0, effect_type="static", pan=40.0, tilt=200.0, crossfade=True))
    return config
