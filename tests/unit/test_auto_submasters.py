"""The submasters of Auto mode on lamps without a dimmer channel, in the
packets that go out, with both light calculations (LM_LIGHT_ENGINE)."""

import numpy as np
import pytest

from auto.submasters import SubmasterColour
from autogen.spatial import ActivationRole
from config.models import ColourBlock, Configuration
from tests.unit.test_auto_dark import LOUD, OUTPUTS, Classic, Show, Table
from utils.artnet.arbiter import _COLOUR_CHANNEL_ATTRS, IDLE_BLACKOUT
from utils.artnet.dmx_manager import FixtureChannelMap, channel_map_of

SETTINGS = (0, 1, 2, 10, 50, 99, 100)
#: Rig, group: pixel bars, and groups where every second lamp has no dimmer.
RIGS = [("dj_edm", "Pixel Bars"), ("festival_mainstage", "Front Pixel Bars"),
        ("club_band", "Front PARs"), ("band_midsize", "LED Bars"),
        ("dj_edm", "Moving Wash"), ("theatre_static", "Back Cyc Wash")]
FULL = ActivationRole.FULL


@pytest.fixture
def show(monkeypatch):
    made, off = [], set()
    build = FixtureChannelMap._build_channel_map

    def without(self):
        build(self)
        if self.fixture.name in off:
            self.dimmer_channels = []
    monkeypatch.setattr(FixtureChannelMap, "_build_channel_map", without)

    def make(output, demo, group, percent=100, seed=0, riff=None, **more):
        config = Configuration.load(f"demos/shows/{demo}.lms")
        if "Pixel" not in group:
            off.update(f.name for f in config.groups[group].fixtures[::2])
        one = Show(output, monkeypatch, demo, seed=seed, role=FULL,
                   energy=LOUD, section=IDLE_BLACKOUT, **more)
        made.append(one)
        one.out.auto(None)
        if riff:
            monkeypatch.setattr(
                "auto.engine.select_rudiments_per_group",
                lambda *_, **__: dict.fromkeys(config.groups, (riff, riff)))
        one.engine.set_group_submaster(group, percent / 100)
        one.out.auto(LOUD)
        one.group = group
        return one
    yield make
    for one in made:
        one.close()


def lamps(one, group=None):
    maps = one.auto.dmx_manager.fixture_maps
    return [channel_map_of(maps, f)
            for f in one.config.groups[group or one.group].fixtures]


def read(one, shown, lamp, *names):
    values = shown[one.arbiter._wire_universe(lamp.universe)]
    return np.array([values[lamp.get_absolute_address(o)[1]]
                     for name in names for o in getattr(lamp, name)], int)


def light_channels(lamp):
    return ["dimmer_channels"] if lamp.dimmer_channels \
        else list(_COLOUR_CHANNEL_ATTRS)


def light(one, shown, lamp):
    return read(one, shown, lamp, *light_channels(lamp))


def assert_same(one, a, b):
    """Byte for byte, pan and tilt within a step of their 16 bits."""
    a, b = ({u: np.frombuffer(v, np.uint8).astype(int) for u, v in s.items()}
            for s in (a, b))
    for wire, coarse, fine in one.out.fine_pairs():
        both = [s[wire][coarse] * 256 + s[wire][fine] for s in (a, b)]
        assert abs(both[0] - both[1]) <= 1
        a[wire][[coarse, fine]] = b[wire][[coarse, fine]]
    for wire in a:
        np.testing.assert_array_equal(a[wire], b[wire])


@pytest.mark.parametrize("demo, group", RIGS)
@pytest.mark.parametrize("percent", SETTINGS)
def test_all_lamps_of_a_group_fall_evenly(show, demo, group, percent):
    for seed in range(4):
        rigs = [show(output, demo, group, value, seed=seed)
                for value in (100, percent) for output in (Classic, Table)]
        if seed == 0 and "Pixel" not in group:
            assert len({bool(m.dimmer_channels)
                        for m in lamps(rigs[0])}) == 2
        assert demo != "club_band" or all(
            m.color_wheel_channels for m in lamps(rigs[0]))
        shone = False
        for number in range(26):
            if number == 8:
                for one in rigs:
                    one.engine.force_fill()
            (full, table_full), (shown, table) = [
                [one.frame()[0] for one in pair]
                for pair in (rigs[:2], rigs[2:])]
            assert_same(rigs[0], full, table_full)
            assert_same(rigs[0], shown, table)
            if percent == 100:
                assert shown == full
            changed = {u: np.frombuffer(shown[u], np.uint8)
                       != np.frombuffer(full[u], np.uint8) for u in full}
            for lamp in lamps(rigs[0]):
                at = light(rigs[0], full, lamp)
                now = light(rigs[2], shown, lamp)
                shone |= at.any()
                assert (abs(now - at * percent / 100) <= 1.0).all()
                if percent:
                    assert now[at * percent >= 100].all()
                # Nothing else changes: no wheel, and with a dimmer no
                # colour. (Muted, a lamp without one gets no colour at all.)
                names = light_channels(lamp) + (
                    [] if percent else ["color_wheel_channels"])
                wire = rigs[0].arbiter._wire_universe(lamp.universe)
                for offset in (o for n in names for o in getattr(lamp, n)):
                    changed[wire][lamp.get_absolute_address(offset)[1]] = False
            assert not {(u, c) for u in changed
                        for c in np.flatnonzero(changed[u]).tolist()}
        assert shone


@OUTPUTS
@pytest.mark.parametrize("colour", [(30, 12, 0), (255, 102, 0), (9, 99, 255)])
@pytest.mark.parametrize("percent", [1, 2, 3, 5, 10, 50])
def test_a_low_setting_neither_goes_out_nor_changes_the_hue(
        show, output, colour, percent):
    one = show(output, "club_band", "Front PARs", percent, riff="static")
    one.engine.set_color_override(colour)
    for _ in range(24):             # it counts from the next bar
        shown = one.frame()[0]
    for lamp in lamps(one):
        if lamp.dimmer_channels:
            assert light(one, shown, lamp).all()
        else:
            red, green, blue = found = [
                read(one, shown, lamp, f"{c}_channels")[0]
                for c in ("red", "green", "blue")]
            assert max(found) >= 1
            assert np.argmax(found) == np.argmax(colour)
            assert np.allclose(found, np.array(colour) * percent / 100,
                               atol=1.0)


@OUTPUTS
def test_both_kinds_change_at_the_same_moment(show, output):
    one = show(output, "club_band", "Front PARs", riff="static")
    one.frame(0.5)
    for percent in (40, 0, 70, 100):
        one.engine.set_group_submaster("Front PARs", percent / 100)
        levels = []
        for _ in range(21):
            shown = one.frame()[0]
            levels.append([light(one, shown, m).max() for m in lamps(one)])
        moved = np.diff(levels, axis=0) != 0
        assert (moved.sum(axis=0) == 1).all(), levels
        assert (moved == moved[:, :1]).all(), levels
        assert bool(max(levels[-1])) == bool(percent)


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("output, step", [
    (Classic, "update_dmx"), (Table, None)])
def test_no_flash_when_a_fill_comes_in_the_middle_of_a_frame(
        show, monkeypatch, output, step, moment):
    """FILL NOW comes from the UI thread."""
    one = show(output, "dj_edm", "Pixel Bars", 10)
    one.frame()
    if step:
        owner, name = one.auto.dmx_manager, step
    else:
        source, = [s for s in one.arbiter._engine._table.sources
                   if hasattr(s, "_made")]
        owner, name = source, "_run"
    real = getattr(owner, name)

    def interrupted(now):
        if moment == "before":
            one.engine.force_fill()
        found = real(now)
        if moment == "after":
            one.engine.force_fill()
        return found
    monkeypatch.setattr(owner, name, interrupted)
    for _ in range(8):
        shown = one.frame()[0]
        assert max(light(one, shown, m).max() for m in lamps(one)) <= 26


@OUTPUTS
def test_a_lamp_of_two_groups_follows_the_one_that_writes_its_colour(
        show, output):
    one = show(output, "club_band", "Front PARs", 20, riff="static")
    one.out.auto(None)
    shared = one.config.groups["Front PARs"].fixtures[0]
    one.config.groups["Movers"].fixtures.append(shared)
    one.engine.set_group_submaster("Movers", 0.6)
    one.out.auto(LOUD)
    order = [g for g in one.config.groups if g in ("Front PARs", "Movers")]
    shown = one.frame()[0]
    lamp = lamps(one)[0]
    assert not lamp.dimmer_channels
    peak = max(one.engine._get_color_for_block())
    assert light(one, shown, lamp).max() == pytest.approx(
        peak * {"Front PARs": 0.2, "Movers": 0.6}[order[-1]], abs=1)


@OUTPUTS
def test_a_lamp_that_gets_another_address_stays_dimmed(show, output):
    one = show(output, "club_band", "Front PARs", 20, riff="static")
    one.frame()
    lamp = one.config.groups["Front PARs"].fixtures[0]
    lamp.address = 400
    one.auto.update_fixtures()
    shown = one.frame()[0]
    peak = max(one.engine._get_color_for_block())
    moved = lamps(one)[0]
    assert moved.base_address >= 399 and not moved.dimmer_channels
    assert light(one, shown, moved).max() == pytest.approx(peak / 5, abs=1)


def test_at_full_the_blocks_are_plain(show):
    one = show(Classic, "dj_edm", "Pixel Bars")

    def colour(group):
        return one.auto.dmx_manager.active_blocks[f"live_{group}"][
            "colour"][1][0][0]
    assert type(colour("Pixel Bars")) is ColourBlock
    one.engine.set_group_submaster("Pixel Bars", 0.5)
    one.frame(2.1)
    assert type(colour("Pixel Bars")) is SubmasterColour
    assert type(colour("Moving Wash")) is ColourBlock
