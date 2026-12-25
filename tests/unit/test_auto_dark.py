"""In Auto mode a lamp without a brightness value is dark.

Looked at in the packets that go out, on the demo rigs, with both light
calculations (LM_LIGHT_ENGINE), with SETUP or SHOW open (the output's idle look
is white there) and in LIVE. Roles and riffs come from a seed, not from the
matcher, whose choice changes with PYTHONHASHSEED."""

import random
import time

import pytest

from audio.realtime_spectral import LiveFeatureFrame
from auto import engine as auto_engine
from autogen.spatial import ActivationRole
from config.models import Configuration
from rudiments.registry import get_intensity_rudiments
from scripts.frame_referee import DEMOS, Today as Classic
from scripts.frame_referee_table import Program as Table
from utils.artnet.arbiter import (
    _COLOUR_CHANNEL_ATTRS, IDLE_BLACKOUT, IDLE_VISIBLE)
from utils.artnet.dmx_manager import FixtureChannelMap, channel_map_of

SEEDS = range(8)
OUTPUTS = pytest.mark.parametrize("output", [Classic, Table],
                                  ids=["classic", "table"])
SECTIONS = pytest.mark.parametrize("section", [IDLE_VISIBLE, IDLE_BLACKOUT])
QUIET, MIDDLE, LOUD = 0.02, 0.5, 0.9


class Show:
    """Auto mode on a demo rig, from its start."""

    def __init__(self, output, monkeypatch, demo, seed=0, energy=MIDDLE,
                 section=IDLE_VISIBLE, role=None, muted=()):
        self.config = Configuration.load(f"demos/shows/{demo}.lms")
        chance = random.Random(f"{demo} {seed}")
        roles = {g: role or chance.choice(list(ActivationRole))
                 for g in self.config.groups}
        names = sorted(get_intensity_rudiments())
        riffs = {g: (chance.choice(names), chance.choice(names))
                 for g in self.config.groups}
        monkeypatch.setattr(auto_engine, "assign_group_roles",
                            lambda *_: dict(roles))
        monkeypatch.setattr(auto_engine, "select_rudiments_per_group",
                            lambda *_, **__: dict(riffs))
        self.out = output(self.config, next(iter(self.config.songs)))
        self.arbiter = self.out.rig.arbiter
        self.arbiter.set_idle_policy(section)
        self.now = self.out.now = 1000.0
        self.out.auto(energy)
        self.auto = self.out._auto
        self.out.auto(None)
        self.engine = self.auto._engine
        self.engine.set_energy_sensitivity(1.0)
        self.engine._window.clear()
        for number in range(100):
            self.engine.on_feature_frame(LiveFeatureFrame(
                number / 86, flux=0.5, transient=0.5, richness=0.5, vocal=0.3,
                centroid=0.4, rms=energy, contrast=0.5, centroid_hz=2000.0))
        for group in muted:
            self.engine.set_group_submaster(group, 0.0)
        self.out.auto(energy)

    def level(self, group):
        """The brightness Auto mode asks for now, 0..255."""
        active = self.auto.dmx_manager.active_blocks.get(f"live_{group}", {})
        return active["dimmer"][1][0][0].intensity if "dimmer" in active else 0

    def shining(self, shown):
        """{group: its lamps with light} in the packets ``shown``."""
        found = {}
        for name, group in self.config.groups.items():
            for lamp in group.fixtures:
                m = channel_map_of(self.auto.dmx_manager.fixture_maps, lamp)
                values = shown[self.arbiter._wire_universe(m.universe)]

                def brightest(*attributes):
                    return max((values[m.get_absolute_address(c)[1]]
                                for a in attributes for c in getattr(m, a)),
                               default=None)
                dimmer = brightest("dimmer_channels")
                if dimmer if dimmer is not None \
                        else brightest(*_COLOUR_CHANNEL_ATTRS):
                    found.setdefault(name, []).append(lamp.name)
        return found

    def frame(self, seconds=0.1):
        """What goes to the lamps and to the 3D view."""
        self.now += seconds
        self.out.now = self.now
        return self.out.frame(None, self.now)

    def play(self, frames=12):
        """Groups without a brightness and groups that shone meanwhile."""
        silent, shone = set(), set()
        for _ in range(frames):
            both = self.frame()
            unlit = {g for g in self.config.groups if self.level(g) < 1}
            for shown in both:
                lit = self.shining(shown)
                assert not unlit & lit.keys(), (self.now, lit)
                shone |= lit.keys()
            silent |= unlit
        return silent, shone

    def close(self):
        self.out.close()


@pytest.fixture
def show(monkeypatch):
    made = []

    def make(output, demo, **more):
        made.append(Show(output, monkeypatch, demo, **more))
        return made[-1]
    yield make
    for one in made:
        one.close()


@pytest.fixture
def no_dimmers(monkeypatch):
    """Washes are lamps with RGB and a shutter, but without a dimmer."""
    build = FixtureChannelMap._build_channel_map

    def without(self):
        build(self)
        if self.fixture.type == "WASH":
            self.dimmer_channels = []
    monkeypatch.setattr(FixtureChannelMap, "_build_channel_map", without)


@OUTPUTS
@SECTIONS
@pytest.mark.parametrize("demo", DEMOS)
@pytest.mark.parametrize("energy", [MIDDLE, LOUD])
def test_a_muted_rig_is_dark(show, output, section, demo, energy):
    for seed in SEEDS:
        groups = Configuration.load(f"demos/shows/{demo}.lms").groups
        one = show(output, demo, seed=seed, energy=energy, section=section,
                   muted=groups)
        silent, shone = one.play()
        assert silent == set(groups) and not shone


@OUTPUTS
@SECTIONS
@pytest.mark.parametrize("demo", DEMOS)
def test_what_very_quiet_music_leaves_out_is_dark(show, output, section, demo):
    silent, shone = set(), set()
    for seed in SEEDS:
        more = show(output, demo, seed=seed, energy=QUIET,
                    section=section).play()
        silent |= more[0]
        shone |= more[1]
    assert silent and shone


@OUTPUTS
@SECTIONS
@pytest.mark.parametrize("demo", DEMOS)
def test_groups_a_fill_leaves_out_are_dark(show, output, section, demo):
    left_out = set()
    for seed in SEEDS:
        one = show(output, demo, seed=seed, section=section)
        one.play(4)
        one.engine.force_fill()
        left_out |= one.play(4)[0]
        one.play(16)                # and after it
    assert left_out


@OUTPUTS
@SECTIONS
@pytest.mark.parametrize("role", list(ActivationRole))
@pytest.mark.parametrize("energy", [QUIET, MIDDLE, LOUD])
def test_lamps_without_a_dimmer_are_dark_too(
        show, no_dimmers, output, section, role, energy):
    one = show(output, "club_band", section=section, role=role, energy=energy,
               muted=["Back Wash", "Front PARs"])
    lamps = one.auto.dmx_manager.fixture_maps
    assert any(not m.dimmer_channels and m.shutter_open
               for m in lamps.values())
    assert {"Back Wash", "Front PARs"} <= one.play()[0]
    one.engine.force_fill()
    one.play()


@OUTPUTS
def test_they_shine_when_they_have_a_brightness(show, no_dimmers, output):
    one = show(output, "club_band", role=ActivationRole.FULL, energy=LOUD)
    assert {"Back Wash", "Front PARs"} <= one.play()[1]


@OUTPUTS
def test_a_muted_lamp_with_a_dimmer_keeps_its_colour(show, output):
    """Its wheel does not turn over white when the group comes back."""
    one = show(output, "club_band", role=ActivationRole.FULL, energy=LOUD,
               muted=["Movers"])
    one.engine.set_color_override((0, 0, 255))
    one.play(24)
    m = one.auto.dmx_manager.fixture_maps[
        one.config.groups["Movers"].fixtures[0].name]
    shown = one.frame()[0][one.arbiter._wire_universe(m.universe)]
    assert any(shown[m.get_absolute_address(c)[1]]
               for c in m.color_wheel_channels)


@OUTPUTS
def test_lamps_in_no_group_are_dark_until_stop(show, output):
    one = show(output, "club_band")
    blinder = one.config.groups.pop("Blinder")
    one.engine.refresh_from_config(one.config)
    one.play(24)
    one.config.groups["Blinder"] = blinder
    for shown in one.frame():
        assert "Blinder" not in one.shining(shown)
    one.auto.stop()
    for shown in one.frame():
        assert one.shining(shown).keys() == one.config.groups.keys()


def test_heads_move_on_in_the_dark(show):
    one = show(Table, "club_band", muted=["Movers"])
    seen = set()
    m = one.auto.dmx_manager.fixture_maps[
        one.config.groups["Movers"].fixtures[0].name]
    for _ in range(20):
        shown = one.frame()[0][one.arbiter._wire_universe(m.universe)]
        seen.add(tuple(shown[m.get_absolute_address(c[0])[1]]
                       for c in (m.pan_channels, m.tilt_channels)))
    assert len(seen) > 10


def test_no_light_while_a_fill_changes_the_blocks(
        show, no_dimmers, monkeypatch):
    """FILL NOW comes from the UI thread: the output may make a frame between
    any two of its steps."""
    one = show(Classic, "dj_edm", role=ActivationRole.GROOVE_ONLY, energy=LOUD)
    one.play(2)
    manager, seen = one.auto.dmx_manager, []

    def watched(name):
        real = getattr(manager, name)

        def step(*args):
            real(*args)
            manager.update_dmx(one.now)
            lit = one.shining({one.arbiter._wire_universe(u): bytes(v)
                               for u, v in manager.dmx_state.items()})
            seen.append({g for g in lit if one.level(g) < 1})
        monkeypatch.setattr(manager, name, step)
    watched("block_started")
    watched("block_ended")
    one.engine.force_fill()
    assert len(seen) > 5 and not any(seen)


def test_stop_without_output_goes_straight_to_dark(show, monkeypatch):
    """Not over the white of SETUP, however long its steps take."""
    one = show(Table, "club_band")
    arbiter = one.arbiter
    del arbiter.start               # the referee's: no loop
    packets = []
    monkeypatch.setattr(
        one.out.rig.sender, "send_dmx",
        lambda universe, values, force=False:
        packets.append((universe, bytes(values))) or True)
    real = arbiter.release_playback_slot
    monkeypatch.setattr(arbiter, "release_playback_slot",
                        lambda owner: (real(owner), time.sleep(0.1)))
    arbiter.start("auto")
    end = time.monotonic() + 10
    while not packets and time.monotonic() < end:
        time.sleep(0.01)
    assert packets
    one.engine.stop()               # dark from here on
    time.sleep(0.1)
    packets.clear()
    one.auto.stop()
    assert packets and not arbiter.running
    for universe, values in packets:
        assert not one.shining(
            {**{arbiter._wire_universe(m.universe): bytes(512) for m
                in one.auto.dmx_manager.fixture_maps.values()},
             universe: values})
