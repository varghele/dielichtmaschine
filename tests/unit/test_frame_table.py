"""The prepared table (utils/frame_table) makes the light of today's output:
made-up shows with random edits, and what is hard to get there by chance.
More shows: scripts/random_shows.py and random_rigs.py. All cases of the
referee: scripts/frame_referee.py check --engine scripts.frame_referee_table:Table."""

import random

import pytest

from config.models import (
    ColourBlock, DimmerBlock, LightBlock, LightLane, MovementBlock,
    PauseLook, ShowPart, Song, SpecialBlock, TimelineData)
from demos.generate_large_rig import SONG, build_large_rig, build_large_show
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from scripts.frame_referee import Case, Today
from scripts.frame_referee_table import Silent, Table
from scripts.random_rigs import play, play_auto
from scripts.random_shows import difference, make_case
from utils.frame_table import lanes as lanes_module, sources
from utils.frame_table.dimmers import Sparkles

NOW = 1000.0


@pytest.fixture
def engines(qapp):
    """make(config, kind): an engine that is closed after the test."""
    made = []

    def make(config, kind=Table):
        made.append(kind(config, SONG))
        return made[-1]
    yield make
    for engine in made:
        engine.close()


def small_show(lanes=(), config=None, parts=None, universes=1, kinds=None):
    """``lanes``: [(targets, its light block)]."""
    config = config or build_large_rig(universes, *([kinds] if kinds else []))
    config.songs[SONG] = Song(name=SONG, parts=parts or [
        ShowPart("A", "#4477cc", "4/4", 120.0, 16, "instant")],
        timeline_data=TimelineData(lanes=[
            LightLane(f"L{n}", targets, light_blocks=[block])
            for n, (targets, block) in enumerate(lanes)]))
    return config


def envelope(**blocks):
    return LightBlock(start_time=0, end_time=60, effect_name="", **{
        f"{kind}_blocks": found for kind, found in blocks.items()})


def lit(group):
    """A show with one group in red."""
    return small_show([([group], envelope(
        dimmer=[DimmerBlock(0.0, 30.0)],
        colour=[ColourBlock(0.0, 30.0, red=255.0)]))])


def first_groups(count):
    return list(build_large_rig(1).groups)[:count]


def alike(frames, others):
    """Whether no channel of the two frames differs by more than 1."""
    return all(abs(a - b) <= 1 for one, other in zip(frames, others)
               for universe in other
               for a, b in zip(one[universe], other[universe]))


# -- the same light ----------------------------------------------------------

@pytest.mark.parametrize("seed", range(3))
def test_a_made_up_show_with_edits(qapp, seed):
    assert difference(make_case(seed)) is None


@pytest.mark.parametrize("silent", (False, True))
@pytest.mark.parametrize("seed", (1, 6, 7))
def test_a_made_up_rig_with_edits_and_touches(qapp, seed, silent):
    assert play(seed, silent=silent) == ""


@pytest.mark.parametrize("seed", (1, 2))
def test_auto_mode_played_with(qapp, seed):
    assert play_auto(seed) == ""


@pytest.mark.parametrize("effect", sorted(DIMMER_REGISTRY))
def test_every_dimmer_effect_is_in_the_table(engines, effect):
    """One that is only in the registry would end the table for the whole
    rig: it belongs into KERNELS of utils/frame_table/dimmers.py too."""
    config = small_show([(first_groups(3), envelope(dimmer=[
        DimmerBlock(0.0, 30.0, effect_type=effect, effect_speed="1/2")]))])
    table, today = engines(config), engines(config, Today)
    seen = set()
    for step in range(12):
        moment = 2.0 + step * 0.37
        one, other = (engine.frame(moment, NOW + moment)
                      for engine in (table, today))
        assert alike(one, other)
        seen.add(str(one))
    assert len(seen) > 1 or effect == "static"


@pytest.mark.parametrize("shape", sorted(MOVEMENT_REGISTRY))
def test_heads_while_the_tempo_glides(qapp, shape):
    """The way round changes with the tempo: always the one of today's
    output. First a block of less than one round, then one of more."""
    config, draw = build_large_rig(1, "heads"), random.Random(shape)
    small_show([([name], envelope(movement=[MovementBlock(
        start, end, effect_type=shape, effect_speed="1",
        pan=draw.uniform(60, 200), tilt=draw.uniform(60, 200),
        pan_amplitude=90.0, tilt_amplitude=60.0,
        target_point=draw.choice((None, [draw.uniform(-5, 5), 2.0, 0.0])))
        for start, end in ((0.3, 4.5), (4.5, 14.0))]))
        for name in config.groups],
        config, [ShowPart("A", "#4477cc", "4/4", 90.0, 1, "instant"),
                 ShowPart("B", "#4477cc", "4/4", 160.0, 8, "gradual")])
    assert difference(Case(lambda: config, [n / 7 for n in range(100)],
                           step=1 / 7)) is None


def test_a_jump_into_the_middle_of_a_fade_and_on(qapp):
    """Half of a fade can round to just under 0.5; the state of that frame
    must not stay for the next ones (gobos and wheels switch there)."""
    beat = 60 / 140
    for start in (1, 4):
        for ramp in (1, 2, 4):
            for name in ("ramp_in", "ramp_out"):
                config = build_large_rig(1)
                small_show([([group], envelope(
                    dimmer=[DimmerBlock(0.0, 40 * beat)],
                    colour=[ColourBlock(0.0, 40 * beat, color_mode="Wheel",
                                        color_wheel_position=200),
                            ColourBlock(
                                start * beat, (start + 9) * beat,
                                color_mode="Wheel", color_wheel_position=90,
                                **{name: ramp * beat})]))
                    for group in config.groups], config,
                    [ShowPart("A", "#4477cc", "4/4", 140.0, 16, "instant")])
                middle = (start + ramp / 2 if name == "ramp_in"
                          else start + 9 - ramp / 2) * beat
                assert difference(Case(lambda: config, [0.3 * beat] + [
                    middle + n / 44 for n in range(6)])) is None, (
                        start, ramp, name)


@pytest.mark.parametrize("effect", sorted(DIMMER_REGISTRY))
def test_lamps_without_a_definition_stay_dark_and_the_rest_plays(
        qapp, effect):
    config = build_large_rig(1)
    *_, unknown = config.groups
    for fixture in config.groups[unknown].fixtures:
        fixture.model = "Not in the library"
    small_show([([name], envelope(
        dimmer=[DimmerBlock(0.0, 9.0, effect_type=effect)],
        colour=[ColourBlock(0.0, 9.0, red=255.0)],
        movement=[MovementBlock(0.0, 9.0, effect_type="circle")],
        special=[SpecialBlock(0.0, 9.0, gobo_index=3)]))
        for name in config.groups], config)
    everywhere = dict.fromkeys(config.groups, "circle")
    assert difference(Case(lambda: config, [1.0, 1.1, 1.7, 2.3], live={
        2: lambda _config: {"shapes": everywhere, "looks": dict.fromkeys(
            config.groups, "wave")}})) is None


def test_two_heads_on_one_address_are_aimed_like_one(engines):
    """Today's output converts to the real yoke once for each of them, so
    the aim is wrong there. Before that both are the same."""
    config = build_large_rig(1, "heads")
    name, group = next(iter(config.groups.items()))
    small_show([([name], envelope(movement=[MovementBlock(
        0.0, 9.0, effect_type="static", pan=127.5, tilt=100.0)]))], config)
    first, second = group.fixtures[:2]
    alone = engines(config).frame(1.0, NOW)[0]
    second.universe, second.address = first.universe, first.address
    second.x, second.y, second.z = first.x, first.y, first.z
    engine = engines(config)
    node, viewer = engine.frame(1.0, NOW)
    assert viewer == engines(config, Today).frame(1.0, NOW)[1]
    rig = engine.table.rig
    lamp = rig.lamps[rig.lamp_of(first)]
    for offset in (*lamp.pan_channels, *lamp.tilt_channels):
        channel = lamp.base_address + offset
        assert node[min(node)][channel] == alone[min(alone)][channel]


# -- edits -------------------------------------------------------------------

def test_only_the_changed_block_is_worked_out_again(engines):
    config = build_large_show(1, bars=16)
    engine = engines(config)
    engine.AHEAD_S = 5.0
    engine.frame(1.0, NOW)
    engine.after()
    lanes = engine.table.sources[0].lanes

    def pieces():
        return {id(p.block): p for stacks in lanes.stacks for stack in stacks
                if stack is not None for p in stack.pieces if p is not None}
    before = pieces()
    lane = config.songs[SONG].timeline_data.lanes[0]
    changed = lane.light_blocks[0].dimmer_blocks[0]
    assert id(changed) in before
    changed.intensity = 10.0
    engine.edited("blocks", lane)
    engine.frame(1.1, NOW + 0.1)
    engine.after()
    after = pieces()
    assert [k for k in before if after[k] is not before[k]] == [id(changed)]


def drag(lane, config):
    lane.light_blocks[0].dimmer_blocks[0].start_time = 5.0


def recolour(lane, config):
    lane.light_blocks[0].colour_blocks[0].red = 90.0


def recolour_a_list(lane, config):
    lane.light_blocks[0].colour_blocks[0].blue = 200.0


def add(lane, config):
    lane.light_blocks[0].dimmer_blocks.append(
        DimmerBlock(1.0, 9.0, intensity=33.0))


def remove(lane, config):
    lane.light_blocks[0].dimmer_blocks.clear()


def new_envelope(lane, config):
    lane.light_blocks.append(envelope(
        dimmer=[DimmerBlock(1.0, 9.0, intensity=33.0)]))


@pytest.mark.parametrize("kind", (Table, Silent))
@pytest.mark.parametrize("edit", (
    drag, recolour, recolour_a_list, add, remove, new_envelope))
def test_an_edit_counts_at_once_and_a_forgotten_one_soon(
        engines, kind, edit):
    """``Silent`` tells nothing: the table must notice by itself and may not
    leave the old light on the stage."""
    [group] = first_groups(1)
    config = lit(group)
    engine = engines(config, kind)
    old = engine.frame(2.0, NOW)
    lane = config.songs[SONG].timeline_data.lanes[0]
    edit(lane, config)
    engine.edited("blocks", lane)
    right = engines(config).frame(2.0, NOW)
    assert right != old
    needed = next(n for n in range(200) if engine.frame(2.0, NOW) == right)
    if kind is Table:
        assert needed == 0
    else:
        assert engine.table.sources[0].repaired == 1


def test_a_forgotten_edit_in_a_long_song_is_found(engines, monkeypatch):
    """Far from what plays, and with next to no time for the search."""
    monkeypatch.setattr(sources, "WATCH_S", 0.0002)
    config = build_large_show(3, bars=96)
    engine = engines(config, Silent)
    engine.frame(1.0, NOW)
    lane = config.songs[SONG].timeline_data.lanes[-1]
    lane.light_blocks[-1].dimmer_blocks[0].intensity = 11.0
    source = engine.table.sources[0]
    assert any(engine.frame(1.0, NOW) and source.repaired
               for _ in range(4000))


@pytest.mark.parametrize("change", ("targets", "mute", "new lane", "mark",
                                    "tempo", "moved"))
def test_what_nobody_has_to_report(engines, change):
    old, new = first_groups(2)
    config = lit(old)
    from config.models import Spot
    config.spots["Mark"] = Spot("Mark", 1.0, -2.0, 1.0)
    lanes = config.songs[SONG].timeline_data.lanes
    heads = [n for n, g in config.groups.items()
             if any(f.type == "MH" for f in g.fixtures)]
    lanes.append(LightLane("heads", heads, light_blocks=[envelope(
        movement=[MovementBlock(0.0, 30.0, effect_type="circle",
                                target_spot_name="Mark")])]))
    lanes.append(LightLane("pulse", heads, light_blocks=[envelope(
        dimmer=[DimmerBlock(0.0, 30.0, effect_type="throb")])]))
    engine = engines(config, Silent)
    before = engine.frame(2.1, NOW)
    if change == "targets":
        lanes[0].fixture_targets = [new]
    elif change == "mute":
        lanes[0].muted = True
    elif change == "new lane":
        lanes.append(LightLane("more", [new], light_blocks=[envelope(
            dimmer=[DimmerBlock(0.0, 30.0)],
            colour=[ColourBlock(0.0, 30.0, blue=255.0)])]))
    elif change == "mark":
        config.spots["Mark"].x = -4.0
        engine.edited("stage")
    elif change == "tempo":
        config.songs[SONG].parts[0].bpm = 97.0
        engine.edited("tempo")
    else:
        config.groups[heads[0]].fixtures[0].x += 3.0
        engine.edited("stage")
    right = engines(config).frame(2.1, NOW)
    assert right != before
    shown = [engine.frame(2.1, NOW) for _ in range(30)]
    assert shown[-1] == right
    if change != "moved":               # that one goes round the lamps
        assert shown[0] == right


def test_a_new_rig_takes_over_without_a_jump(engines):
    config = make_case(5, edits=False, live=False).build()
    engine = engines(config)
    for number in range(20):
        engine.frame(2.0 + number / 44, NOW + number / 44)
    old = engine.table
    config.fixtures[0].address, config.fixtures[1].address = \
        config.fixtures[1].address, config.fixtures[0].address
    engine.edited("rig")
    assert engine.table is not old
    today = engines(config, Today)
    for number in range(20, 24):
        at = number / 44
        assert engine.frame(2.0 + at, NOW + at)[1] == \
            today.frame(2.0 + at, NOW + at)[1]


def test_heads_go_on_from_where_they_are_after_a_new_rig(engines):
    """With a speed limit; it started again from the new aim."""
    config = build_large_rig(1, "heads")
    small_show([(list(config.groups), envelope(movement=[
        MovementBlock(0.0, 2.0, pan=20.0, tilt=60.0),
        MovementBlock(2.0, 30.0, pan=230.0, tilt=200.0)]))], config)
    engine, today = engines(config), engines(config, Today)
    for one in (engine, today):
        one.rig.player.dmx_manager.set_max_pan_tilt_speed(45.0)
    shown = []
    for number in range(20):
        at = number / 44
        if number == 12:
            config.fixtures[-1].address += 60
            engine.edited("rig")
            today.edited("rig")
        shown.append(engine.frame(1.9 + at, NOW + at))
        assert alike(shown[-1], today.frame(1.9 + at, NOW + at)), number
    assert shown[13] != shown[12]


def test_a_pause_look_aims_again_at_once_after_a_change_on_the_stage(
        engines):
    config = small_show(config=build_large_rig(1, "heads"))
    engine, today = engines(config), engines(config, Today)
    for one in (engine, today):
        one.pause_look(PauseLook(mode="scene", scene="test/Aim"))
    before = engine.frame(None, NOW)
    for fixture in config.fixtures:
        fixture.x += 3.0
    for one in (engine, today):
        one.edited("stage")
    right = today.frame(None, NOW + 0.02)
    assert not alike(right, before)
    assert alike(engine.frame(None, NOW + 0.02), right)


def test_a_moved_fixture_without_a_definition_moves_the_others_places(
        engines):
    """It is dark, but has its place in the grid of a look."""
    config = build_large_rig(1)
    name = max(config.groups, key=lambda n: len(config.groups[n].fixtures))
    small_show([([name], envelope(
        dimmer=[DimmerBlock(0.0, 30.0)],
        colour=[ColourBlock(0.0, 30.0, red=255.0, look="rainbow",
                            second_color=[0.0, 0.0, 255.0])]))], config)
    unknown = config.groups[name].fixtures[0]
    unknown.model = "Not in the library"
    engine = engines(config)
    before = engine.frame(2.1, NOW)
    unknown.x, unknown.z = unknown.x + 40.0, unknown.z + 9.0
    engine.edited("stage")
    right = engines(config, Today).frame(2.1, NOW)
    assert right != before
    assert engine.frame(2.1, NOW) == right


# -- the rare layers ---------------------------------------------------------

def test_the_other_layers_stay_fast_beside_a_rare_one(engines):
    config = make_case(1, edits=False, live=False).build()
    engine, today = engines(config), engines(config, Today)
    for one in (engine, today):
        one.pause_look(PauseLook(mode="warm_white"))
    assert engine.frame(None, NOW) == today.frame(None, NOW)
    player = engine.table.sources[1].of
    player.render = None                # it must not be asked
    assert engine.frame(2.0, NOW + 1) == today.frame(2.0, NOW + 1)


def test_a_paused_song_holds_its_light(engines):
    config = make_case(2, edits=False, live=False).build()
    engine, today = engines(config), engines(config, Today)
    for one in (engine, today):
        one.frame(3.0, NOW)
        one.hold(True)
    held = [engine.frame(3.0 + n / 9, NOW + n) for n in range(1, 4)]
    assert held[0] == held[1] == held[2] == today.frame(3.5, NOW + 1)


# -- working ahead -----------------------------------------------------------

def test_it_works_ahead_a_little_at_a_time(engines, monkeypatch):
    # The clock ends no slice, so a slow computer counts the same rounds.
    monkeypatch.setattr(sources, "SLICE_S", 3600.0)
    config = build_large_show(3, bars=16)
    engine = engines(config)
    engine.frame(1.0, NOW)
    lanes, asked = engine.table.sources[0].lanes, []

    def after_a_few_steps():
        asked.append(1)
        return len(asked) > 4       # and stays so, like a clock
    rounds = 1
    while not engine.table.prepare(after_a_few_steps):
        asked.clear()
        rounds += 1
        assert rounds < 5000
    assert rounds > 20
    # All that comes in the next seconds is there now.
    known = set(lanes.programs)
    for number in range(1, 60):
        engine.frame(1.0 + number / 10, NOW + number / 10)
    assert set(lanes.programs) == known


def test_a_sparkle_that_begins_was_drawn_before(engines, monkeypatch):
    """Its first frame took ten times as long as the others."""
    config = small_show([(first_groups(3), envelope(
        dimmer=[DimmerBlock(2.0, 9.0, effect_type="sparkle")]))])
    engine = engines(config)
    engine.AHEAD_S = 0.2
    late, draw = [], Sparkles.draw

    def counted(self, rows, step):
        late.extend(rows.tolist())
        draw(self, rows, step)
    for number in range(100):
        with monkeypatch.context() as patch:
            patch.setattr(Sparkles, "draw", counted)
            engine.frame(1.0 + number / 44, NOW + number / 44)
        engine.after()
    assert engine.table.rig.sparkles._names
    assert not late


def test_the_memory_has_a_limit(engines, monkeypatch):
    config = build_large_show(3, bars=48)
    engine = engines(config)
    engine.frame(0.0, NOW)
    source = engine.table.sources[0]
    limit = 6 * source.lanes.bytes
    monkeypatch.setattr(lanes_module, "PROGRAM_BYTES", limit)
    seen = set()
    for number in range(60):
        engine.frame(number, NOW + number)
        seen |= set(source.lanes.programs)
        assert source.lanes.bytes <= limit
        assert source.lanes.bytes == sum(
            p.bytes for p in source.lanes.programs.values())
    assert len(seen) > len(source.lanes.programs)
