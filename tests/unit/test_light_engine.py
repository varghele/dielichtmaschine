"""The prepared table behind the arbiter (utils/artnet/light_engine.py):
which code makes the light, what happens after an error, and how a changed
rig takes over. That both make the same light is the referee's job
(test_frame_referee.py, scripts/frame_referee.py)."""
from __future__ import annotations

import sys
import threading
import time

import pytest

from config.models import FixtureGroup, Spot
from demos.generate_large_rig import build_large_show
from scripts import benchmark_universes as benchmark
from utils import user_warnings
from utils.artnet import light_engine
from utils.artnet.arbiter import OutputArbiter
from utils.artnet.dmx_manager import DMXManager
from utils.artnet.live_engine import LiveEngine
from utils.frame_table.busk import LazyManager
from utils.frame_table.table import FrameTable
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK


@pytest.fixture
def make(monkeypatch):
    """Rigs of one universe that play the same moment of the same show."""
    monkeypatch.setattr(benchmark.LoopbackSender, "send_dmx",
                        lambda *args, **kwargs: True)
    made = []

    def make(engine="table", scene="show+look"):
        rig = benchmark.Rig(build_large_show(1, bars=16), engine=engine)
        made.append(rig)
        rig.set_scene(scene)
        return rig
    yield make
    for rig in made:
        rig.close()


@pytest.fixture
def warned():
    """The messages of Help > Warnings about the calculation."""
    user_warnings.get_log().clear()
    yield lambda: [e for e in user_warnings.get_log().entries()
                   if "calculation of the light" in e.message]
    user_warnings.get_log().clear()


def tick(rig, at):
    rig.position = benchmark.START_S + at
    return rig.arbiter.tick_once(1000.0 + at)


def close(one, other):
    """The referee's measure: rounding may differ by one step."""
    return one.keys() == other.keys() and all(
        abs(a - b) <= 1 for u in one for a, b in zip(one[u], other[u]))


def table_of(rig):
    return rig.arbiter._engine._table


def broken(*_args, **_kwargs):
    raise ZeroDivisionError("on purpose")


def remap(rig):
    """What the window does after an edit of the rig."""
    rig.player.update_fixtures(force=True)


@pytest.mark.parametrize("wanted, table", [
    (None, True), ("", True), ("table", True), ("nonsense", True),
    ("classic", False), (" Classic ", False)])
def test_the_switch(monkeypatch, wanted, table):
    if wanted is None:
        monkeypatch.delenv("LM_LIGHT_ENGINE", raising=False)
    else:
        monkeypatch.setenv("LM_LIGHT_ENGINE", wanted)
    assert OutputArbiter().uses_table is table


def test_the_table_makes_the_light(make, monkeypatch):
    rig, classic = make(), make("classic")
    monkeypatch.setattr(rig.player, "render", broken)
    monkeypatch.setattr(rig.live, "render", broken)
    assert classic.arbiter._engine is None
    for at in (0.0, 0.1, 0.7):
        assert close(tick(rig, at), tick(classic, at))


class TestAfterAnError:
    @pytest.fixture
    def rigs(self, make):
        rig, classic = make(), make("classic")
        assert close(tick(rig, 0.0), tick(classic, 0.0))
        return rig, classic

    def test_the_same_frame_comes_from_the_old_code(
            self, rigs, monkeypatch, warned):
        rig, classic = rigs
        calls = []
        monkeypatch.setattr(FrameTable, "frame", lambda *a, **k: (
            calls.append(1), broken()))
        for at in (0.1, 0.2, 0.3):
            assert close(tick(rig, at), tick(classic, at))
        assert calls == [1]                 # not tried again
        assert [entry.count for entry in warned()] == [1]
        assert table_of(rig) is None

    @pytest.mark.parametrize("where", ["_merge", "prepare", "follow"])
    def test_wherever_it_happens(self, rigs, monkeypatch, warned, where):
        rig, classic = rigs
        if where == "follow":               # a new rig takes over
            rig.config.fixtures[0].type = "BAR"
            remap(rig)
            rig.arbiter._engine.ready(wait=True)
        monkeypatch.setattr(FrameTable, where, broken)
        rig.arbiter._engine.prepare(lambda: False)
        assert close(tick(rig, 0.1), tick(classic, 0.1))
        assert table_of(rig) is None and len(warned()) == 1

    def test_a_table_that_cannot_be_made(self, make, monkeypatch, warned):
        monkeypatch.setattr(FrameTable, "__init__", broken)
        rig, classic = make(), make("classic")
        for at in (0.0, 0.1):
            assert close(tick(rig, at), tick(classic, at))
        assert [entry.count for entry in warned()] == [1]

    @pytest.mark.parametrize("by", ["rig", "start"])
    def test_the_next_try(self, rigs, monkeypatch, by):
        rig, classic = rigs
        with monkeypatch.context() as patch:
            patch.setattr(FrameTable, "frame", broken)
            tick(rig, 0.1), tick(classic, 0.1)
        assert table_of(rig) is None
        remap(rig)                          # the same rig is no reason
        tick(rig, 0.2), tick(classic, 0.2)
        assert table_of(rig) is None
        if by == "rig":
            for each in (rig, classic):
                each.config.fixtures[0].address += 1
                remap(each)
        else:
            monkeypatch.setattr(OutputArbiter, "_loop", lambda *args: None)
            rig.arbiter.start("test")
            rig.arbiter.release_loop("test")
        assert close(tick(rig, 0.3), tick(classic, 0.3))
        assert table_of(rig) is not None
        assert rig.arbiter._engine.error is None

    def test_a_paused_song_stays_lit(self, rigs, monkeypatch):
        rig, _classic = rigs
        rig.player.pause_playback()
        before = tick(rig, 0.1)
        monkeypatch.setattr(FrameTable, "frame", broken)
        assert close(tick(rig, 0.1), before)
        assert any(before[1])


class TestAPausedSongKeepsItsLight:
    """It holds what it showed when it was paused, also after edits. Its
    lanes are muted here meanwhile: calculated again, it would be dark."""

    @pytest.fixture
    def rigs(self, make):
        rigs = make(scene="timeline"), make("classic", scene="timeline")
        for rig in rigs:
            tick(rig, 0.0)
            rig.player.pause_playback()
            tick(rig, 0.1)
        return rigs

    @staticmethod
    def mute(rigs):
        for rig in rigs:
            for lane in rig.player.light_lanes:
                lane.muted = True

    @staticmethod
    def same(rigs):
        for at in (0.2, 0.3, 0.4):
            table, classic = (tick(rig, at) for rig in rigs)
            assert any(map(any, classic.values()))
            assert close(table, classic)

    def test_with_a_new_table(self, rigs):
        self.mute(rigs)
        rigs[0].arbiter._engine.rebuild()
        self.same(rigs)

    def test_with_a_new_patch_just_before(self, rigs):
        for rig in rigs:
            rig.config.fixtures[0].address += 1
            remap(rig)
        self.mute(rigs)
        self.same(rigs)

    def test_with_other_maps_of_the_same_patch(self, rigs):
        for rig in rigs:
            manager = DMXManager(rig.config, rig.player.fixture_definitions)
            rig.config.groups["More"] = FixtureGroup("More", [])
            rig.arbiter.set_fixture_maps(manager.fixture_maps, rig.config)
        self.mute(rigs)
        self.same(rigs)

    def test_after_an_error(self, rigs, monkeypatch):
        self.mute(rigs)
        monkeypatch.setattr(FrameTable, "frame", broken)
        self.same(rigs)

    def test_when_no_new_table_can_be_made(self, rigs, monkeypatch, warned):
        self.mute(rigs)
        monkeypatch.setattr(FrameTable, "__init__", broken)
        rigs[0].arbiter._engine.rebuild()
        self.same(rigs)
        assert table_of(rigs[0]) is None and len(warned()) == 1


def test_an_arbiter_without_a_project_is_no_error(warned):
    arbiter = OutputArbiter(sender=object())
    arbiter.set_fixture_maps({})
    assert arbiter.tick_once(0.0) == {}
    assert not warned()


class TestAChangedRig:
    """The running loop goes on with the old light meanwhile."""

    @pytest.fixture
    def held(self, make, monkeypatch):
        """A rig that plays; the next table waits for ``go``."""
        rig = make()
        tick(rig, 0.0)
        go, build = threading.Event(), light_engine.TableEngine._build

        def slow(engine, args):
            assert go.wait(10)
            return build(engine, args)
        monkeypatch.setattr(light_engine.TableEngine, "_build", slow)
        rig.go = go
        yield rig
        go.set()

    @staticmethod
    def loop_tick(rig, at):
        """As the loop does it: nothing is waited for."""
        rig.position = benchmark.START_S + at
        return rig.arbiter._tick(1000.0 + at, threading.Event())

    def test_it_is_made_beside_the_old_one(self, held):
        old, engine = table_of(held), held.arbiter._engine
        moved = held.config.fixtures[0]
        lamp = held.arbiter._fixture_maps[moved.name]
        moved.address = 500
        remap(held)
        start = time.perf_counter()
        frame = self.loop_tick(held, 0.1)
        assert table_of(held) is old and any(frame[1])
        assert time.perf_counter() - start < 5
        held.go.set()
        engine.ready(wait=True)
        self.loop_tick(held, 0.2)
        assert table_of(held) is not old
        assert held.arbiter._fixture_maps[moved.name].base_address \
            != lamp.base_address

    def test_two_changes_in_a_row(self, held):
        for address in (400, 300):
            held.config.fixtures[0].address = address
            remap(held)
        held.go.set()
        tick(held, 0.1)
        rig = table_of(held).rig
        assert rig.lamps[rig.lamp_of(held.config.fixtures[0])] \
            .base_address == 299

    def test_a_change_while_the_first_one_is_made(self, make, monkeypatch):
        rig, build = make(), light_engine.TableEngine._build
        calls = []

        def interrupted(engine, args):
            calls.append(1)
            if len(calls) == 1:
                rig.config.fixtures[0].address = 300
                remap(rig)
            return build(engine, args)
        monkeypatch.setattr(light_engine.TableEngine, "_build", interrupted)
        tick(rig, 0.0)
        tick(rig, 0.1)
        found = table_of(rig).rig
        assert found.lamps[found.lamp_of(rig.config.fixtures[0])] \
            .base_address == 299

    def test_the_same_maps_again_change_nothing(self, make):
        rig = make()
        tick(rig, 0.0)
        table = table_of(rig)
        remap(rig)
        tick(rig, 0.1)
        assert table_of(rig) is table

    def test_a_turned_axis_is_found_by_itself(self, make):
        rig, classic = make(), make("classic")
        tick(rig, 0.0), tick(classic, 0.0)
        table = table_of(rig)
        for each in (rig, classic):
            for fixture in each.config.fixtures:
                fixture.invert_pan = True
        rig.arbiter.stage_changed()
        tick(rig, 0.1), tick(classic, 0.1)
        assert close(tick(rig, 0.2), tick(classic, 0.2))
        assert table_of(rig) is not table

    def test_a_truss_that_takes_its_lamps_along(self, make, qapp):
        """The Stage tab turns and raises a truss while the song plays."""
        from gui.StageView import StageView
        rig, classic, still = make(), make("classic"), make()
        for each in (rig, classic, still):
            tick(each, 0.0)
        for each in (rig, classic):
            view = StageView()
            view.set_config(each.config)
            truss = view.add_stage_element_at("truss-straight", 0.0, 0.0)
            for fixture in each.config.fixtures:
                if fixture.type == "MH":
                    fixture.docked_to = truss.element_id
            view.set_config(each.config)
            item = next(i for i in view.stage_element_items
                        if i.element is truss)
            view.turn_stage_element(item, 45)
            view.set_truss_height(truss, 7.5)
            each.arbiter.stage_changed()
        for at in (0.1, 0.2, 0.3, 1.0, 2.0):
            now = tick(rig, at)
            assert close(now, tick(classic, at)), at
        assert rig.arbiter._engine.error is None
        assert not close(now, tick(still, 2.0)), "the heads aim as before"

    def test_another_project(self, make):
        rig = make()
        tick(rig, 0.0)
        rig.arbiter.forget_universes()
        assert table_of(rig) is None
        assert not rig.arbiter._engine.ready()


def test_the_song_is_prepared_before_play(make, monkeypatch):
    rig = make(scene="idle")
    tick(rig, 0.0)
    table = table_of(rig)
    assert [source.of for source in table._waiting] == [rig.player]
    prepared = table._waiting[0]
    rig.set_scene("timeline")
    tick(rig, 0.1)
    assert prepared in table_of(rig).sources
    rig.player.stop_playback()
    tick(rig, 0.2)
    assert table_of(rig)._waiting == [prepared]
    rig.player.cleanup()
    tick(rig, 0.3)
    assert table_of(rig)._waiting == []


@pytest.mark.parametrize("engine, built", [("table", False),
                                           ("classic", True)])
def test_running_effects_need_no_managers(make, monkeypatch, engine, built):
    made = []
    init = DMXManager.__init__

    def counted(self, *args, **kwargs):
        made.append(1)
        init(self, *args, **kwargs)
    rig = make(engine, scene="idle")
    monkeypatch.setattr(DMXManager, "__init__", counted)
    rig.set_scene("effects-stagger")
    tick(rig, 0.0)
    assert rig.engine.active_slots() and bool(made) is built


def test_a_live_slot_can_still_be_rendered_the_old_way():
    made = []
    engine = LiveEngine(lambda *args: made.append(args) or object(),
                        lazy=True)
    manager = engine._manager_factory("structure")
    assert isinstance(manager, LazyManager) and not made


def test_an_edit_of_a_playing_block_is_seen_at_once(make):
    rig, classic = make(scene="timeline"), make("classic", "timeline")
    tick(rig, 0.0), tick(classic, 0.0)
    for each in (rig, classic):
        for lane in each.player.light_lanes:
            with TIMELINE_EDIT_LOCK.of(lane):
                for envelope in lane.light_blocks:
                    for block in envelope.dimmer_blocks:
                        block.intensity = 33
    assert close(tick(rig, 0.1), tick(classic, 0.1))


class TestShortTurns:
    def test_only_while_a_frame_is_made(self, make, monkeypatch):
        usual, seen = sys.getswitchinterval(), []
        rig = make()
        send = OutputArbiter._send

        def spy(*args):
            seen.append(sys.getswitchinterval())
            return send(*args)
        monkeypatch.setattr(OutputArbiter, "_send", spy)
        tick(rig, 0.0)
        assert seen == [pytest.approx(light_engine.SHORT_TURN_S)]
        assert sys.getswitchinterval() == usual

    def test_two_outputs_and_an_error(self):
        usual = sys.getswitchinterval()
        with pytest.raises(ZeroDivisionError):
            with light_engine.short_turns():
                with light_engine.short_turns():
                    pass
                assert sys.getswitchinterval() < usual
                broken()
        assert sys.getswitchinterval() == usual


def test_changes_from_the_window_while_it_runs(make):
    """The window adds and removes groups, marks, effects and blocks while
    frames are made. None of that may end the table."""
    rig = make()
    config, lanes = rig.config, rig.player.light_lanes
    names = list(config.groups)
    rig.arbiter.start("test")
    end, number = time.monotonic() + 2.0, 0
    while time.monotonic() < end:
        number += 1
        extra = f"extra {number % 40}"
        if config.groups.pop(extra, None) is None:
            config.groups[extra] = FixtureGroup(
                extra, list(config.groups[names[0]].fixtures))
        if config.spots.pop(extra, None) is None:
            config.spots[extra] = Spot(name=extra, x=1.0, y=1.0)
        rig.arbiter.stage_changed()
        colours = rig.state.colours
        if colours.pop(names[0], None) is None:
            colours[names[0]] = rig.swatches[0]
        lane = lanes[number % len(lanes)]
        with TIMELINE_EDIT_LOCK.of(lane):
            lane.light_blocks[0].end_time += 0.001
        if number % 100 == 0:
            rig.player.update_fixtures(force=True)
        assert rig.arbiter._engine.error is None
    assert rig.arbiter._frames_sent > 10
    rig.arbiter.release_loop("test")
